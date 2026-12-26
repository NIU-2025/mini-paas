from functools import wraps
from math import isfinite

from qdrant_client import QdrantClient, models as m
from qdrant_client.http.exceptions import UnexpectedResponse

from .errors import IngestionError

INDEXES = {'doc_id': 'integer', 'version_id': 'integer', 'owner_user_id': 'integer',
           'visibility_scope': 'keyword', 'source_type': 'keyword', 'document_type': 'keyword',
           'is_current': 'bool'}


def remote(method):
    @wraps(method)
    def run(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except IngestionError:
            raise
        except UnexpectedResponse as exc:
            status = exc.status_code
            raise IngestionError(f'qdrant_http_{status}', '向量库拒绝请求，请检查密钥、集合及索引配置',
                                 status in (408, 409, 429) or status >= 500) from None
        except Exception:
            raise IngestionError('qdrant_unavailable', '向量库操作失败，请检查 Qdrant 服务和存储空间', True) from None
    return run


def selector(**values):
    return m.Filter(must=[m.FieldCondition(key=k, match=m.MatchValue(value=v)) for k, v in values.items()])


def payload(doc, chunk):
    return dict(chunk_id=chunk.chunk_uid, doc_id=doc.id, version_id=chunk.version_id,
                visibility_scope=doc.visibility_scope, owner_user_id=doc.owner_user_id,
                document_type=doc.document_type, source_type=doc.source_type, chunk_index=chunk.chunk_index,
                chunk_text=chunk.content, is_current=False)


class QdrantStore:
    def __init__(self, config, timeout=20):
        self.config = config
        self.client = QdrantClient(url=config.qdrant_url, api_key=config.qdrant_api_key or None,
                                   timeout=timeout, check_compatibility=False)
        self.name = config.qdrant_collection
        self.dimension = config.embedding_dimensions
        self.dense_threshold = config.knowledge_dense_score_threshold
        self.bm25_threshold = config.knowledge_bm25_score_threshold
        self.candidate_stats = {}

    def search_schema(self):
        info = self.client.get_collection(self.name)
        vectors = info.config.params.vectors
        dense = vectors.get('dense') if isinstance(vectors, dict) else None
        if not dense or dense.size != self.dimension or dense.distance != m.Distance.COSINE:
            raise IngestionError('index_dimension', '向量集合维度或距离配置不兼容')
        return self.text_ready(info)

    def candidates(self, filters, query, limit, timeout):
        lexical = isinstance(query, str)
        threshold = self.bm25_threshold if lexical else self.dense_threshold
        rows = self.client.query_points(collection_name=self.name,
            query=m.TextQuery(text=query) if lexical else query,
            using='chunk_text' if lexical else 'dense', query_filter=filters, limit=limit, score_threshold=threshold,
            with_payload=['doc_id', 'version_id', 'chunk_id'], with_vectors=False, timeout=timeout).points
        valid = [p for p in rows if isinstance(getattr(p, 'score', None), (int, float))
                 and not isinstance(p.score, bool) and isfinite(p.score) and p.score >= threshold
                 and (p.payload or {}).get('chunk_id') == str(p.id)]
        self.candidate_stats['bm25' if lexical else 'dense'] = {
            'threshold': threshold, 'returned': len(rows), 'accepted': len(valid)}
        if getattr(self, 'evaluation_scores', False):
            self.candidate_stats['bm25' if lexical else 'dense']['scores'] = [p.score for p in valid]
        from app.agent import retrieval_details as rag
        step = rag.current.get()
        if step:
            candidates = [rag.candidate((str(p.id), p.payload.get('doc_id'), p.payload.get('version_id')),
                                        accepted_rank=i, score=p.score) for i, p in enumerate(valid[:rag.LIMIT], 1)]
            # Totals for an omitted tail can only be shown when its document
            # versions are covered by the retained rows' current ACL check.
            versions = {(row['doc_id'], row['version_id']) for row in candidates
                        if rag.number(row['doc_id']) and rag.number(row['version_id'])}
            covered = all(rag.number(p.payload.get('doc_id')) and rag.number(p.payload.get('version_id'))
                          and (p.payload['doc_id'], p.payload['version_id']) in versions
                          for p in valid[rag.LIMIT:])
            rag.record(step, candidates, top_k=limit, threshold=threshold, returned_count=len(rows),
                       accepted_count=len(valid), total=len(valid), scope_covered=covered)
        return [(str(p.id), (p.payload or {}).get('doc_id'), (p.payload or {}).get('version_id'))
                for p in valid]

    @remote
    def ensure(self, *, create=True):
        client, name = self.client, self.name
        if not self.dimension:
            raise IngestionError('embedding_config', '请配置向量维度')
        if tuple(map(int, client.info().version.split('.')[:2])) < (1, 20):
            raise IngestionError('qdrant_version', '请将 Qdrant 升级到 1.20.0 或以上版本')
        if not client.collection_exists(name):
            if not create:
                raise IngestionError('qdrant_missing', '受管向量集合缺失，拒绝自动创建')
            try:
                client.create_collection(name, vectors_config={
                    'dense': m.VectorParams(size=self.dimension, distance=m.Distance.COSINE, on_disk=True)
                }, on_disk_payload=True)
            except UnexpectedResponse as exc:
                if exc.status_code != 409:
                    raise
        info = client.get_collection(name)
        vectors = info.config.params.vectors
        dense = vectors.get('dense') if isinstance(vectors, dict) else None
        if not dense or dense.size != self.dimension or dense.distance != m.Distance.COSINE:
            raise IngestionError('qdrant_dimension', '向量库配置与当前模型不符，请核对集合和向量维度')
        for key, kind in INDEXES.items():
            existing = info.payload_schema.get(key)
            if not existing:
                client.create_payload_index(name, key, field_schema=m.PayloadSchemaType(kind), wait=True)
            elif existing.data_type != kind:
                raise IngestionError('qdrant_schema', '向量库字段索引类型不匹配')
        if not self.text_ready(info):
            schema = m.TextIndexParams(type='text', tokenizer='multilingual', lowercase=True,
                                       scoring=m.TextScoringParams(type='bm25'))
            client.create_payload_index(name, 'chunk_text', field_schema=schema, wait=True)
        actual = client.get_collection(name)
        if not self.text_ready(actual) or not INDEXES.keys() <= actual.payload_schema.keys():
            raise IngestionError('qdrant_schema', '全文索引未就绪，请检查 Qdrant 版本及索引配置', True)

    @staticmethod
    def text_ready(info):
        index = info.payload_schema.get('chunk_text')
        params = index.params if index else None
        return (getattr(params, 'tokenizer', None) == 'multilingual' and bool(getattr(params, 'scoring', False))
                and params.lowercase is not False)

    @remote
    def upsert(self, doc, chunks, vectors):
        points = [m.PointStruct(id=c.chunk_uid, vector={'dense': vector}, payload=payload(doc, c))
                  for c, vector in zip(chunks, vectors, strict=True)]
        self.client.upsert(self.name, points, wait=True)

    @remote
    def verify(self, doc, chunks, current=False):
        points = self.client.retrieve(self.name, ids=[c.chunk_uid for c in chunks],
                                      with_payload=True, with_vectors=['dense'])
        by_id = {str(p.id): p for p in points}
        for c in chunks:
            point = by_id.get(c.chunk_uid)
            if (not point or point.payload != dict(payload(doc, c), is_current=current) or not isinstance(point.vector, dict)
                    or len(point.vector.get('dense', [])) != self.dimension):
                raise IngestionError('point_mismatch', '向量库中的正文、归属或向量维度校验失败', True)

    @remote
    def count(self, version_id):
        return self.client.count(self.name, count_filter=selector(version_id=version_id), exact=True).count

    @remote
    def mark(self, version_id, current):
        self.client.set_payload(self.name, payload={'is_current': current},
                                points=selector(version_id=version_id), wait=True)

    @remote
    def delete(self, doc_id):
        if self.client.collection_exists(self.name):
            self.client.delete(self.name, points_selector=m.FilterSelector(filter=selector(doc_id=doc_id)), wait=True)

    def require_identity(self, db):
        from .identity import check_index
        check_index(db, self.config)

    @remote
    def prune(self, doc_id, version_id):
        filters = selector(doc_id=doc_id, version_id=version_id)
        self.client.delete(self.name, points_selector=m.FilterSelector(filter=filters), wait=True)
