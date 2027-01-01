"""Online retrieval. No text from the vector service enters external model requests."""
from collections import defaultdict
from threading import BoundedSemaphore
from time import monotonic

from qdrant_client import models as m

from app.core.config import settings as cfg
from app.services.personal_model_config import ModelConfigError, resolve_version
from app.models import User
from app.models.knowledge import KnowledgeVersion as V, KnowledgeDocument as D, KnowledgeChunk as C
from .permission_service import visible, admin
from .identity import check_index, identity
from .embedding_client import EmbeddingClient
from .qdrant_store import QdrantStore, selector
from .reranker_client import RerankerClient
from app.agent import retrieval_details as rag
from app.agent.accounting import Step, skipped_retrieval
from .reports.periods import utc, local
from .errors import IngestionError
from .evidence import pack
from .search_schema import AdminSearch

slots = BoundedSemaphore(cfg.knowledge_search_concurrency)


def fusion(lists, limit, k=60, *, channels=(), degraded=False):
    scores = defaultdict(float)
    step = rag.current.get()
    ranks = defaultdict(dict)
    count = 0
    for index, rows in enumerate(lists):
        for rank, key in enumerate(dict.fromkeys(rows), 1):
            scores[key] += 1 / (k + rank)
            if step and index < len(channels):
                ranks[key][channels[index] + '_rank'] = rank
                count += 1
    result = sorted(scores, key=scores.get, reverse=True)[:limit]
    if step and channels:
        try:
            rows = [rag.candidate(key, fusion_rank=i, rrf_score=scores[key], **ranks[key])
                    for i, key in enumerate(result[:rag.LIMIT], 1)]
            rag.record(step, rows, total=len(result), input_count=count, unique_count=len(scores),
                       top_k=limit, state='single_channel' if degraded else 'ok')
            if degraded:
                step.status = 'warning'
        except Exception:
            rag.log.warning('Fusion details omitted')
    return result


def constraints(db, user, args):
    query = visible(user)
    values = {'is_current': True}
    if not admin(user):
        if isinstance(args, AdminSearch):
            raise PermissionError
        values.update(visibility_scope='user', owner_user_id=user.id)
    elif isinstance(args, AdminSearch):
        if args.target_user_id:
            if not db.get(User, args.target_user_id):
                raise PermissionError
            values.update(visibility_scope='user', owner_user_id=args.target_user_id)
        elif args.scope != 'all':
            values['visibility_scope'] = args.scope
    for name in ('source_type', 'document_type', 'doc_id'):
        if value := getattr(args, name):
            values[name] = value
    for name, value in values.items():
        if name != 'is_current':
            query = query.where((D.id if name == 'doc_id' else getattr(D, name)) == value)
    start, end = args.bounds()
    if start or end:
        query = query.where(D.source_type == 'report')
        if start:
            query = query.where(D.report_period_start >= utc(start))
        if end:
            query = query.where(D.report_period_end <= utc(end))
        if args.period:
            query = query.where(D.report_period_start == utc(start), D.report_period_end == utc(end))
    return query.where(D.current_version_id.is_not(None)), selector(**values)


def authorized(db, user, args, keys, config=None):
    if not keys:
        return []
    config = cfg if config is None else config
    db.rollback()  # fresh MySQL read view, including role changes during an external call
    if user.status != 'active':
        raise PermissionError
    check_index(db, config)
    query, _ = constraints(db, user, args)
    rows = db.execute(query.add_columns(V, C).join(V, V.id == D.current_version_id)
                      .join(C, C.version_id == V.id).where(
                          C.chunk_uid.in_([key[0] for key in keys]), C.document_id == D.id, V.document_id == D.id,
                          V.status == 'active', V.embedding_identity == identity(config),
                          V.index_generation == config.qdrant_collection, C.parse_status == 'succeeded',
                          C.embedding_status == 'succeeded', C.index_status == 'succeeded'))
    hits = {}
    for d, v, c in rows:
        hits[(c.chunk_uid, d.id, v.id)] = dict(doc_id=d.id, version_id=v.id, version_number=v.version_number,
            chunk_uid=c.chunk_uid, title=d.title, source_locator=c.source_locator, content=c.content,
            period_start=str(local(d.report_period_start)) if d.report_period_start else None,
            period_end=str(local(d.report_period_end)) if d.report_period_end else None)
    return [hits[key] for key in keys if key in hits]


class KnowledgeRetriever:
    def __init__(self, db, user, config=None, reranker_snapshot=None):
        self.db, self.user = db, user
        self.config = (cfg if config is None else config).model_copy()
        self.reranker_snapshot = reranker_snapshot
        self.timings = {}
        self.candidates = []
        self.requests = 0
        self.errors = 0

    def remaining(self, maximum):
        left = self.deadline - monotonic()
        if left < 0.1:
            raise TimeoutError
        return min(maximum, left)

    def timed(self, stage, callback):
        start = monotonic()
        self.requests += 1
        try:
            if stage == 'reranker':
                model = self.reranker_snapshot.model_name if self.reranker_snapshot else self.config.reranker_model
                with Step('reranker', 'model') as step:
                    rag.record(step, state='unavailable', input_count=len(self.candidates), model=model)
                    token = rag.ranking.set((self.candidates, model))
                    try:
                        order = callback()
                        if step.context and step.details and step.details.get('state') == 'unavailable':
                            rag.record(step, input_count=len(self.candidates), output_count=len(order), model=model)
                        return order
                    finally:
                        rag.ranking.reset(token)
            names = {'embedding': 'query_embedding', 'qdrant_dense': 'dense_search', 'qdrant_bm25': 'bm25_search'}
            with Step(names.get(stage, stage), 'retrieval') as step:
                if stage in ('qdrant_dense', 'qdrant_bm25'):
                    lane = stage.split('_')[1]
                    rag.record(step, state='unavailable', top_k=getattr(self.config, f'knowledge_{lane}_top_k'),
                               threshold=getattr(self.config, f'knowledge_{lane}_score_threshold'))
                return callback()
        except Exception:
            self.errors += 1
            raise
        finally:
            self.timings[stage] = round((monotonic()-start)*1000)

    def search(self, args, mode='hybrid', *, evaluation=False, platform=False):
        cfg = self.config
        self.evaluation = evaluation
        self.start = monotonic()
        self.deadline = self.start + cfg.knowledge_search_timeout_seconds
        self.result = dict(status='unavailable', retrieval_mode='none', rerank_status='skipped', warnings=[], hits=[])
        if not cfg.knowledge_retrieval_enabled or not slots.acquire(False):
            self.result['warnings'].append('检索功能未启用或服务繁忙')
            return self.result
        try:
            if platform or self.reranker_snapshot is not None:
                from .platform_index import read_generation
                self.db.rollback()
                with read_generation() as self.config:
                    self.execute(args, mode)
            else:
                self.execute(args, mode)
            self.remaining(1)
        except PermissionError:
            self.result.update(status='forbidden', hits=[], warnings=['用户或范围不可用'])
        except ModelConfigError:
            raise
        except IngestionError as exc:
            self.result.update(status='unavailable', hits=[], warnings=[str(exc)])
        except Exception:
            self.db.rollback()
            self.result.update(status='unavailable', hits=[], warnings=['知识检索暂不可用，请检查索引、数据库和连接'])
        finally:
            slots.release()
            phases = {'embedding': 'query_embedding', 'qdrant_dense': 'dense_search',
                      'qdrant_bm25': 'bm25_search', 'fusion': 'rank_fusion',
                      'reranker': 'reranker', 'evidence_selection': 'evidence_selection'}
            skipped_retrieval([name for key, name in phases.items() if key not in self.timings], self.result['rerank_status'])
        self.result.update(duration_ms=round(1000*(monotonic()-self.start)), timings=self.timings)
        if evaluation:
            return self.result
        if not self.result['hits']:
            return self.result
        try:
            with Step('initial_pack', 'retrieval') as step:
                packed = pack(self.result, 0, cfg.knowledge_context_max_bytes, cfg.knowledge_context_max_tokens)
                rag.hits(step, packed['hits'], state='ok' if packed['hits'] else 'budget_exhausted')
                return packed
        except Exception:
            return dict(self.result, status='unavailable', hits=[], warnings=['分词器不可用，请检查配置'])

    def execute(self, args, mode):
        cfg = self.config
        db, user, result = self.db, self.user, self.result
        docs, filters = constraints(db, user, args)
        ids = docs.with_only_columns(D.id)
        if args.period or args.period_start or args.period_end:
            allowed = db.scalars(ids.limit(1001)).all()
            if len(allowed) > 1000:
                raise IngestionError('scope', '匹配的报告过多，请缩小范围')
            if allowed:
                filters.must.append(m.FieldCondition(key='doc_id', match=m.MatchAny(any=allowed)))
        else:
            allowed = db.scalar(ids.limit(1))
        if not allowed:
            result['status'] = 'no_data'
            return
        check_index(db, cfg)
        db.rollback()
        store = QdrantStore(cfg, timeout=min(6, int(self.remaining(6))))
        store.evaluation_scores = self.evaluation
        lanes = {}
        try:
            lexical = self.timed('schema', store.search_schema)
            if mode != 'bm25':
                try:
                    vector = self.timed('embedding', lambda: EmbeddingClient(cfg).embed(
                        [args.query], timeout=self.remaining(7))[0])
                    lanes['dense'] = self.timed('qdrant_dense', lambda: store.candidates(
                        filters, vector, cfg.knowledge_dense_top_k, max(1, int(self.remaining(6)))))
                except Exception as exc:
                    from app.services.system_logs import emit_event
                    emit_event('rag','dense_unavailable','degraded',error=exc)
                    result['warnings'].append('语义召回不可用')
            if mode != 'dense':
                try:
                    if not lexical:
                        raise ValueError
                    lanes['bm25'] = self.timed('qdrant_bm25', lambda: store.candidates(
                        filters, args.query, cfg.knowledge_bm25_top_k, max(1, int(self.remaining(6)))))
                except Exception as exc:
                    from app.services.system_logs import emit_event
                    emit_event('rag','bm25_unavailable','degraded',dependency='qdrant',error=exc,
                               code='BM25_INDEX_MISSING' if not lexical else 'BM25_QUERY_FAILED')
                    result['warnings'].append('BM25 全文索引或查询不可用')
        finally:
            store.client.close()
        if not lanes:
            return
        result['channel_stats'] = getattr(store, 'candidate_stats', {})
        result['thresholds'] = {'dense': cfg.knowledge_dense_score_threshold, 'bm25': cfg.knowledge_bm25_score_threshold}
        result['retrieval_mode'] = 'hybrid' if len(lanes) == 2 else next(iter(lanes))
        start = monotonic()
        try:
            with Step('rank_fusion', 'retrieval'):
                keys = fusion(lanes.values(), cfg.knowledge_fusion_top_k, channels=tuple(lanes),
                              degraded=mode == 'hybrid' and len(lanes) == 1)
        finally:
            self.timings['fusion'] = round((monotonic()-start)*1000, 2)
        with Step('retrieval_auth', 'retrieval') as step:
            hits = authorized(db, user, args, keys, cfg)
            rag.hits(step, hits)
        self.candidates = hits
        result['candidate_count'] = len(hits)
        if mode == 'hybrid' and len(lanes) < 2:
            result['partial'] = True
        empty = 'unavailable' if result.get('partial') else 'no_match'
        if not hits:
            result['status'] = empty
            return
        db.rollback()
        if mode == 'hybrid':
            if self.reranker_snapshot:
                self.reranker_snapshot = resolve_version(db, user.id, 'reranker', self.reranker_snapshot.id)
                db.rollback()
            if self.reranker_snapshot or (self.evaluation and all((cfg.reranker_api_url, cfg.reranker_api_key, cfg.reranker_model))):
                try:
                    order = self.timed('reranker', lambda: RerankerClient(cfg, self.reranker_snapshot).rank(args.query,
                        [h['content'] for h in hits], self.remaining(cfg.reranker_timeout_seconds)))
                    hits = [hits[i] for i in order]
                    result['rerank_status'] = 'available'
                except Exception as exc:
                    from app.services.system_logs import emit_event
                    emit_event('rag','rerank_fallback','degraded',dependency='reranker',error=exc)
                    result['rerank_status'] = 'unavailable'
                    result['warnings'].append('个人重排服务暂不可用，请检查地址、协议和密钥，已沿用召回顺序')
            else:
                result['rerank_status'] = 'not_configured'
                result['warnings'].append('未配置重排服务')
        keys = [(h['chunk_uid'], h['doc_id'], h['version_id']) for h in hits]
        start = monotonic()
        try:
            with Step('evidence_selection', 'retrieval') as step:
                verified = authorized(db, user, args, keys, cfg)
                result['hits'] = verified[:cfg.knowledge_final_top_k]
                rag.hits(step, result['hits'], authorized_count=len(verified), top_k=cfg.knowledge_final_top_k)
        finally:
            self.timings['evidence_selection'] = round((monotonic()-start)*1000, 2)
        result['status'] = ('degraded' if result['warnings'] else 'available') if result['hits'] else empty
