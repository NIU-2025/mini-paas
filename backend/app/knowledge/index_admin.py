"""Admin-side preview and submission. Never expose provider responses or credentials."""
from datetime import timedelta
from uuid import uuid4
import math
import httpx
from sqlalchemy import select, func
from app.core.config import settings
from app.models.embedding import Generation, IndexControl
from app.models.knowledge import KnowledgeIndex, KnowledgeAudit, KnowledgeDocument as D, KnowledgeVersion as V, utcnow
from app.services.personal_model_config import validate_endpoint, ModelConfigError, _cipher
from .platform_index import control, config_for, seal
from .identity import identity, check_index
from .embedding_client import EmbeddingClient
from .qdrant_store import QdrantStore
from .errors import IngestionError


def retained():
    return select(D, V).join(V, V.document_id == D.id).where(
        D.deleted_at.is_(None), V.status.in_(('active', 'superseded')))


def totals(db):
    docs, chunks = db.execute(retained().with_only_columns(func.count(func.distinct(D.id)),
        func.coalesce(func.sum(V.chunk_count), 0))).one()
    return int(docs), int(chunks)


def audit(db, actor, action, row):
    db.add(KnowledgeAudit(actor_id=actor, action='embedding_' + action,
        details=dict(generation=row.id, source=row.source_id, status=row.status, key_version=row.key_version)))


def public(row):
    if not row:
        return None
    fields = ('id source_id collection mode endpoint model revision dimensions chunk_limit status documents chunks '
              'done_docs done_chunks failures error created_at started_at finished_at cleanup_after cleanup_state key_version')
    return {**{name: getattr(row, name) for name in fields.split()}, 'has_key': bool(row.credential),
            'protocol':'openai_embeddings'}


def required_bytes(chunks, dimensions):
    # Dense vectors, payload, BM25 and transient segment merges. This is a floor for planning.
    return 128 * 1024**2 + chunks * (dimensions * 8 + max(8192, settings.knowledge_chunk_size * 12))


def capacity(chunks, dimensions, measured=None):
    required = required_bytes(chunks, dimensions)
    available = None
    try:
        response = httpx.get(str(settings.prometheus_base_url).rstrip('/') + '/api/v1/query',
            params={'query':settings.embedding_capacity_query}, timeout=settings.prometheus_timeout_seconds,
            trust_env=False, follow_redirects=False)
        response.raise_for_status()
        values = response.json()['data']['result']
        if len(values) == 1:
            available = int(float(values[0]['value'][1]))
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OverflowError):
        pass
    if available is None and measured is not None:
        available = measured * 1024**2
    if available is None:
        raise ModelConfigError('无法获取 Qdrant 卷空闲空间，请实测后填写可用 MiB')
    if available < required:
        raise ModelConfigError('Qdrant 卷空间不足，预计至少需要 %d MiB' % math.ceil(required / 1024**2))
    return dict(required_bytes=required, available_bytes=available)


def probe(cfg):
    vector = EmbeddingClient(cfg).embed(['Mini-PaaS embedding connection test'], timeout=12)[0]
    if not any(vector):
        raise IngestionError('embedding_zero', '向量服务返回了零向量')
    return vector


def prepare(db, body):
    _cipher()
    state = db.get(IndexControl, 1)
    active = db.get(Generation, state.active_id) if state.active_id else None
    if body.adopt:
        if active:
            raise ModelConfigError('已有生效代际，不能再次导入')
        check_index(db, settings)
        cfg = settings.model_copy()
        mode = 'adopt'
    else:
        if not body.model or not body.revision or not body.dimensions:
            raise ModelConfigError('请填写模型、版本和维度')
        endpoint = validate_endpoint(body.endpoint)
        key = body.api_key
        if not key and active and endpoint == active.endpoint:
            key = config_for(active).embedding_api_key
        if not key or not key.isascii() or not key.isprintable() or key.strip() != key:
            raise ModelConfigError('请填写有效密钥，变更地址时须重新输入')
        if any(key in value or '|' in value for value in (body.model, body.revision, endpoint)):
            raise ModelConfigError('模型字段无效，请勿填入密钥')
        cfg = settings.model_copy(update=dict(embedding_model=body.model, embedding_revision=body.revision,
            embedding_dimensions=body.dimensions, embedding_api_base_url=endpoint, embedding_api_key=key,
            embedding_chunk_limit=body.chunk_limit))
        if active:
            same = (active.endpoint, active.model, active.revision, active.dimensions, active.chunk_limit) == (
                endpoint, body.model, body.revision, body.dimensions, body.chunk_limit)
            mode = 'rotate' if same else 'rebuild'
        else:
            mode = 'initialize'
    validate_endpoint(cfg.embedding_api_base_url)
    return cfg, mode, active


def preview(db, actor, body):
    cfg, mode, active = prepare(db, body)
    source_id = active.id if active else None
    key_version = active.key_version if active else 0
    docs, chunks = totals(db)
    if mode == 'initialize' and (docs or db.scalar(select(KnowledgeIndex.id).limit(1))):
        raise ModelConfigError('存在已登记索引或文档，请先核验并接管旧索引')
    db.rollback()
    probe(cfg)
    store = QdrantStore(cfg, timeout=5)
    try:
        store.client.info()
        if mode == 'initialize' and store.client.collection_exists(settings.qdrant_collection):
            raise ModelConfigError('检测到已有集合，请先通过离线核验登记原索引')
        if mode == 'adopt' and not store.search_schema():
            raise ModelConfigError('原索引缺少 BM25 全文索引')
    finally:
        store.client.close()
    space = capacity(chunks, cfg.embedding_dimensions, body.free_mib) if mode in ('initialize','rebuild') else {}
    state = control(db, exclusive=True)
    if state.active_id != source_id or state.job_id:
        raise ModelConfigError('生效配置已变化或已有迁移在执行，请刷新')
    if source_id and db.get(Generation, source_id).key_version != key_version:
        raise ModelConfigError('平台密钥已更新，请刷新')
    # A draft is never selected by readers. Only its creator can confirm it.
    row = Generation(request_id=str(body.request_id), actor_id=actor, source_id=source_id,
        collection='mp_' + uuid4().hex,
        marker=str(uuid4()), mode=mode, endpoint=cfg.embedding_api_base_url, model=cfg.embedding_model,
        revision=cfg.embedding_revision, dimensions=cfg.embedding_dimensions, chunk_limit=cfg.embedding_chunk_limit,
        identity=identity(cfg), status='draft', documents=docs, chunks=chunks, key_version=key_version + 1)
    db.add(row)
    db.flush()
    seal(row, cfg.embedding_api_key)
    audit(db, actor, 'preview', row)
    return {**public(row), **space}


def submit(db, actor, generation_id, free_mib):
    draft = db.get(Generation, generation_id)
    if not draft or draft.actor_id != actor:
        raise ModelConfigError('待确认配置不存在')
    if draft.status != 'draft':
        return public(draft)
    if draft.mode in ('initialize','rebuild'):
        capacity(totals(db)[1], draft.dimensions, free_mib)
    db.rollback()
    state = control(db, exclusive=True)
    if state.job_id:
        if state.job_id == generation_id:
            return public(db.get(Generation, generation_id))
        raise ModelConfigError('已有迁移任务在运行')
    row = db.scalar(select(Generation).where(Generation.id == generation_id).with_for_update())
    if row.status != 'draft':
        return public(row)
    if row.source_id != state.active_id or row.created_at < utcnow() - timedelta(minutes=30):
        raise ModelConfigError('预览已失效，请重新测试并预览')
    active = db.get(Generation, state.active_id) if state.active_id else None
    if active and row.key_version != active.key_version + 1:
        raise ModelConfigError('密钥版本已变化，请重新预览')
    if row.mode == 'rotate':
        key = config_for(row).embedding_api_key
        active.key_version += 1
        seal(active, key)
        row.credential = None
        row.status, row.finished_at = 'succeeded', utcnow()
        audit(db, actor, 'rotate', active)
    else:
        if row.mode == 'adopt':
            if identity(settings) != row.identity:
                raise ModelConfigError('旧配置已变化，请重新预览')
            row.collection = settings.qdrant_collection
        if row.mode == 'initialize' and (totals(db)[0] or db.scalar(select(KnowledgeIndex.id).limit(1))):
            raise ModelConfigError('原索引已变化，请重新核验')
        state.job_id, state.cancel = row.id, False
        row.status = 'queued'
        audit(db, actor, 'start', row)
    return public(row)
