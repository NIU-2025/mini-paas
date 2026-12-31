"""Resumable blue/green build. Each transaction owns one bounded, idempotent step."""
from app.services.system_logs import observe as observe_event
import logging
import time
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid5
from sqlalchemy import delete, func, or_, select, update
from qdrant_client import models as m

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.embedding import Generation, IndexControl, BuildVersion as Build, StagedChunk as Stage
from app.models.knowledge import KnowledgeChunk as C, KnowledgeVersion as V, KnowledgeDocument as D
from app.models.knowledge import KnowledgeIndex, KnowledgeJob, utcnow
from . import chunker
from .embedding_client import EmbeddingClient
from .errors import IngestionError
from .generation_verification import GenerationVerificationError, verify_generation
from .identity import check_index
from .index_admin import audit, probe, retained, totals
from .platform_index import config_for, control
from .qdrant_store import QdrantStore

log = logging.getLogger(__name__)
MARK = 'mini_paas_generation'
TERMINAL = ('succeeded','cancelled','failed')


def require(condition, reason):
    if not condition:
        raise GenerationVerificationError(reason)


def marker(store):
    return (store.client.get_collection(store.name).config.metadata or {}).get(MARK)


def own_collection(row, store):
    require(row.collection == store.name and marker(store) == row.marker, '集合归属校验失败，已拒绝操作')


@observe_event('embedding', 'qdrant', success='completed')
def prepare_target(db, row, cfg, store):
    probe(cfg)
    registered = db.scalar(select(KnowledgeIndex).where(KnowledgeIndex.collection_name == row.collection))
    if row.mode == 'adopt':
        check_index(db, cfg)
        require(store.client.collection_exists(store.name), '原索引不存在，不能接管')
        require(marker(store) in (None, row.marker), '原集合属于其他代际')
        return
    require(not registered or (not registered.ready and registered.identity == row.identity and row.owned),
            '目标索引已登记，拒绝覆盖')
    if not store.client.collection_exists(store.name):
        require(not row.owned, '目标集合丢失，请重新发起迁移')
        # No create-or-reuse: a collision must never cause writes to the other collection.
        store.client.create_collection(store.name, vectors_config={
            'dense':m.VectorParams(size=row.dimensions, distance=m.Distance.COSINE, on_disk=True)},
            on_disk_payload=True, metadata={MARK:row.marker})
    own_collection(row, store)
    row.owned = True
    store.ensure(create=False)
    if not registered:
        db.add(KnowledgeIndex(collection_name=row.collection, identity=row.identity, ready=False))


def pending_jobs(db):
    return db.scalar(select(KnowledgeJob.id).where(or_(
        KnowledgeJob.status.not_in(TERMINAL), KnowledgeJob.sync_pending.is_(True))).limit(1).with_for_update())


def source_rows(db, version):
    return select(C).where(C.document_id == version.document_id, C.version_id == version.id).order_by(C.chunk_index)


def stage_split(db, row, version, item):
    """Copy only oversized versions into a private staging area until commit."""
    limit = row.chunk_limit
    if not limit or not db.scalar(select(C.id).where(C.version_id == version.id, C.token_count > limit).limit(1)):
        return
    count = 0
    for chunk in db.scalars(source_rows(db, version)):
        block = SimpleNamespace(text=chunk.content, locator=chunk.source_locator)
        for content, tokens, locator in chunker.split([block], tokenizer=settings.knowledge_tokenizer,
                                                       size=limit, overlap=0):
            require(tokens <= limit and count < settings.knowledge_max_chunks,
                    '重新分块超过限制，请选择更大的分块上限或更换模型')
            db.add(Stage(generation_id=row.id, version_id=version.id, chunk_index=count, content=content,
                chunk_uid=str(uuid5(UUID(row.marker), f'{version.id}/{count}')), token_count=tokens,
                source_locator=locator, chunk_metadata=chunk.chunk_metadata))
            count += 1
    require(count > 0, '重新分块没有生成有效正文')
    item.split, item.expected = True, count
    row.chunks += count - version.chunk_count
    db.flush()


def staged(row, version_id):
    return select(Stage).where(Stage.generation_id == row.id, Stage.version_id == version_id).order_by(Stage.chunk_index)


def add_batch(db, row, store, cfg, doc, version, item):
    if item is None:
        require(version.chunk_count > 0 and db.scalar(select(func.count(C.id)).where(
            C.version_id == version.id, C.document_id == doc.id, C.parse_status == 'succeeded')) == version.chunk_count,
            '原版本分块缺失，无法重建')
        item = Build(generation_id=row.id, document_id=doc.id, version_id=version.id,
            expected=version.chunk_count, original_count=version.chunk_count, cursor=0,
            current=doc.current_version_id == version.id)
        db.add(item)
        stage_split(db, row, version, item)
    query = staged(row, version.id) if item.split else source_rows(db, version)
    rows = db.scalars(query.offset(item.cursor).limit(cfg.embedding_batch_size)).all()
    require(rows and all(c.chunk_index == item.cursor + i for i, c in enumerate(rows)), '分块序号不连续')
    vectors = EmbeddingClient(cfg).embed([c.content for c in rows], timeout=25)
    require(all(any(vector) for vector in vectors), '向量服务返回了零向量')
    store.upsert(doc, rows, vectors)
    store.verify(doc, rows)
    item.cursor += len(rows)
    row.done_chunks += len(rows)
    if item.cursor == item.expected:
        item.current = doc.current_version_id == version.id
        store.mark(version.id, item.current)
        item.complete = True
        if item.current:
            row.done_docs += 1


def align_one(db, row, cfg, store):
    # Versions and their chunks are immutable until a migration. Reconcile
    # deletions and current flags again after draining every old writer.
    entries = retained().outerjoin(Build, (Build.generation_id == row.id) & (Build.version_id == V.id))
    entry = db.execute(entries.add_columns(Build).where(or_(Build.version_id.is_(None),
        Build.complete.is_(False))).order_by(V.id).limit(1)).first()
    if entry:
        add_batch(db, row, store, cfg, *entry)
        return False
    if row.status == 'rebuilding':
        return True
    for item, doc, version in db.execute(select(Build, D, V).outerjoin(D, D.id == Build.document_id)
            .outerjoin(V, V.id == Build.version_id).where(Build.generation_id == row.id)):
        if not doc or doc.deleted_at or not version or version.status not in ('active','superseded'):
            store.prune(item.document_id, item.version_id)
            db.execute(delete(Stage).where(Stage.generation_id == row.id, Stage.version_id == item.version_id))
            db.delete(item)
            return False
        require(item.original_count == version.chunk_count and version.document_id == doc.id, '源版本发生变化')
        if item.current != (doc.current_version_id == version.id):
            item.current = doc.current_version_id == version.id
            store.mark(version.id, item.current)
    row.documents, _ = totals(db)
    row.chunks = int(db.scalar(select(func.sum(Build.expected)).where(Build.generation_id == row.id)) or 0)
    row.done_docs, row.done_chunks = row.documents, row.chunks
    return True


def validate_source(db, row):
    source = db.get(Generation, row.source_id) if row.source_id else row
    for doc, version in db.execute(retained()):
        require((doc.current_version_id == version.id) == (version.status == 'active'),
                '当前版本指针与文档状态不一致')
        require((version.index_generation, version.embedding_identity, version.embedding_model,
                 version.embedding_dimension) == (source.collection, source.identity, source.model, source.dimensions),
                '源版本模型或索引代际不一致')
    invalid = select(D.id).outerjoin(V, (V.id == D.current_version_id) & (V.document_id == D.id)
        & (V.status == 'active')).where(D.deleted_at.is_(None), D.current_version_id.is_not(None), V.id.is_(None))
    require(not db.scalar(invalid.limit(1)), '当前文档缺少有效版本')


@observe_event('embedding', 'qdrant', success='completed')
def verify_target(db, row, cfg, store):
    validate_source(db, row)
    def chunks_for(version):
        item = db.get(Build, (row.id, version.id))
        if row.mode == 'adopt':
            return version.chunk_count, source_rows(db, version)
        require(item and item.complete and item.cursor == item.expected, '版本重建未完成')
        return item.expected, staged(row, version.id) if item.split else source_rows(db, version)
    counts = verify_generation(db, store, chunks_for=chunks_for)
    vector = probe(cfg)
    for value, field in ((vector, 'dense'), (m.TextQuery(text='Mini-PaaS'), 'chunk_text')):
        store.client.query_points(collection_name=store.name, query=value, using=field,
            limit=1, with_payload=False, with_vectors=False, timeout=6)
    row.done_docs = row.documents = totals(db)[0]
    row.done_chunks = row.chunks = counts['chunks']


def clear_stage(db, row):
    for model in (Stage, Build):
        db.execute(delete(model).where(model.generation_id == row.id))


@observe_event('embedding', 'qdrant', success='completed')
def switch(db, row, store, state):
    require(state.frozen and state.job_id == row.id and state.active_id == row.source_id and not state.cancel,
            '切换条件已变化')
    require(row.mode == 'initialize' or not pending_jobs(db), '仍有入库任务，已拒绝切换')
    if row.mode == 'adopt':
        require(marker(store) in (None, row.marker), '原集合归属已变化')
        store.client.update_collection(store.name, metadata={MARK:row.marker})
        row.owned = True
    own_collection(row, store)
    index = db.scalar(select(KnowledgeIndex).where(KnowledgeIndex.collection_name == row.collection).with_for_update())
    require(index and index.identity == row.identity, '目标索引身份不一致')
    if state.active_id:
        old = db.get(Generation, state.active_id)
        require(old.status == 'active' and old.collection != row.collection, '原代际不可切换')
        old.status, old.cleanup_state = 'retired', 'retained'
        old.cleanup_after = utcnow() + timedelta(hours=settings.embedding_retention_hours)
    for doc, version in db.execute(retained()):
        item = db.get(Build, (row.id, version.id))
        if item and item.split:
            db.execute(delete(C).where(C.version_id == version.id))
            for chunk in db.scalars(staged(row, version.id)):
                db.add(C(document_id=doc.id, version_id=version.id, chunk_uid=chunk.chunk_uid,
                    qdrant_point_id=chunk.chunk_uid, chunk_index=chunk.chunk_index, content=chunk.content,
                    source_locator=chunk.source_locator, token_count=chunk.token_count, chunk_metadata=chunk.chunk_metadata,
                    parse_status='succeeded', embedding_status='succeeded', index_status='succeeded'))
            version.chunk_count = item.expected
            version.processing_metadata = {**(version.processing_metadata or {}), 'embedding_chunk_limit':row.chunk_limit}
            db.flush()
        else:
            db.execute(update(C).where(C.version_id == version.id).values(
                embedding_status='succeeded', index_status='succeeded'))
        version.index_generation, version.embedding_identity = row.collection, row.identity
        version.embedding_model, version.embedding_dimension = row.model, row.dimensions
    index.ready = True
    row.status, row.finished_at = 'active', utcnow()
    state.active_id, state.job_id, state.frozen, state.cancel = row.id, None, False, False
    clear_stage(db, row)
    audit(db, row.actor_id, 'switch', row)


@observe_event('embedding', 'qdrant', success='completed')
def stop(db, row, state, status, message=None):
    if state.job_id != row.id:
        return
    row.status, row.finished_at, row.error = status, utcnow(), message
    state.job_id, state.cancel, state.frozen = None, False, False
    row.cleanup_state = 'retained'
    row.cleanup_after = utcnow() + timedelta(hours=settings.embedding_retention_hours)
    if row.mode == 'adopt':
        # A failed import never owns the existing collection.
        row.collection = 'unadopted_' + row.request_id
    audit(db, row.actor_id, status, row)


def advance(db, row, state):
    if state.cancel:
        stop(db, row, control(db, exclusive=True), 'cancelled')
        return
    if state.frozen and row.frozen_at:
        require((utcnow() - row.frozen_at).total_seconds() < settings.knowledge_job_timeout_seconds,
                '等待旧任务或对齐校验超时，已恢复写入')
    if row.status == 'draining':
        if row.mode != 'initialize' and pending_jobs(db):
            row.next_at = utcnow() + timedelta(seconds=2)
            return
        row.status = 'verifying' if row.mode == 'adopt' else 'aligning'
        return
    cfg = config_for(row)
    store = QdrantStore(cfg)
    try:
        if row.status == 'queued':
            prepare_target(db, row, cfg, store)
            row.started_at = row.started_at or utcnow()
            row.documents, row.chunks = totals(db)
            row.status = 'rebuilding'
        elif row.status in ('rebuilding','aligning'):
            if row.mode != 'adopt':
                own_collection(row, store)
                if not align_one(db, row, cfg, store):
                    return
            if row.status == 'rebuilding':
                locked = control(db, exclusive=True)
                require(locked.job_id == row.id, '迁移任务已变化')
                locked.frozen = True
                row.frozen_at = utcnow()
                row.status = 'draining'
            else:
                row.status = 'verifying'
        elif row.status == 'verifying':
            verify_target(db, row, cfg, store)
            row.status = 'switching'
        elif row.status == 'switching':
            locked = control(db, exclusive=True)
            if locked.cancel:
                stop(db, row, locked, 'cancelled')
                return
            require(store.search_schema() and store.client.count(store.name, exact=True).count == row.chunks,
                    '切换前集合校验失败')
            switch(db, row, store, locked)
        else:
            raise GenerationVerificationError('未知迁移状态')
    finally:
        store.client.close()


def step(db):
    # MySQL releases this exclusive claim on disconnect. Every batch is
    # repeatable using deterministic point IDs and a transactional cursor.
    job_id = select(IndexControl.job_id).where(IndexControl.id == 1).scalar_subquery()
    row = db.scalar(select(Generation).where(Generation.id == job_id,
        Generation.status.in_(('queued','rebuilding','draining','aligning','verifying','switching')))
        .with_for_update(skip_locked=True))
    if not row:
        return False
    state = db.get(IndexControl, 1)
    if state.job_id != row.id or (not state.cancel and row.next_at > utcnow()):
        return False
    try:
        with db.begin_nested():
            advance(db, row, state)
            row.attempts, row.error = 0, None
    except Exception as exc:
        # Never commit a partial SQL switch, including on a flush/constraint error.
        if not db.is_active:
            raise
        state = control(db, exclusive=True)
        if state.job_id != row.id:
            return False
        row.failures += 1
        message = str(exc) if isinstance(exc, (IngestionError, GenerationVerificationError)) else '迁移失败，请检查数据库、Qdrant、剩余空间和模型连接'
        if isinstance(exc, IngestionError) and exc.code == 'embedding_http_400':
            message += '。如分块超过模型输入长度，请减小分块上限后重新预览'
        if isinstance(exc, IngestionError) and exc.retryable and row.attempts < 2 and not state.cancel:
            row.attempts += 1
            row.next_at = utcnow() + timedelta(seconds=5 * 2**row.attempts)
            row.error = message
        else:
            stop(db, row, state, 'cancelled' if state.cancel else 'failed', message)
    return True


@observe_event('embedding', 'qdrant', success='completed')
def cleanup(db):
    now = utcnow()
    expired = db.scalar(select(Generation).where(Generation.status == 'draft',
        Generation.created_at < now - timedelta(minutes=30)).limit(1).with_for_update(skip_locked=True))
    if expired:
        db.delete(expired)
        return
    row = db.scalar(select(Generation).where(Generation.status.in_(('retired','failed','cancelled')),
        Generation.cleanup_after <= now, Generation.cleanup_state.in_(('pending','retained','retry')))
        .order_by(Generation.cleanup_after).limit(1).with_for_update(skip_locked=True))
    if not row:
        return
    state = db.get(IndexControl, 1)
    if row.id in (state.active_id, state.job_id):
        return
    if row.mode == 'adopt' and row.status != 'retired':
        row.credential, row.cleanup_state, row.cleanup_after = None, 'cleaned', None
        return
    store = QdrantStore(settings.model_copy(update={'qdrant_collection':row.collection}))
    try:
        if row.status == 'retired':
            current = db.get(Generation, state.active_id)
            require(current and current.status == 'active' and current.collection != row.collection, '生效代际异常')
            cfg = config_for(current)
            check_index(db, cfg)
            serving = QdrantStore(cfg)
            try:
                own_collection(current, serving)
                require(serving.search_schema(), '生效索引不可用')
            finally:
                serving.client.close()
        if store.client.collection_exists(row.collection):
            own_collection(row, store)
            # An adopted collection is only eligible once a successor has committed.
            require(row.mode != 'adopt' or row.owned, '未接管集合，拒绝删除')
            require(not db.scalar(select(V.id).join(D, D.id == V.document_id).where(
                D.deleted_at.is_(None), V.status.in_(('active','superseded')),
                V.index_generation == row.collection).limit(1)), '仍有版本使用此代际')
            require(store.client.delete_collection(row.collection), '向量库未确认删除')
    except Exception:
        row.cleanup_state = 'retry'
        row.cleanup_after = now + timedelta(minutes=10)
        row.error = '清理失败，请检查集合归属、版本引用和向量库连接，将自动重试'
        return
    finally:
        store.client.close()
    if row.owned:
        db.execute(delete(KnowledgeIndex).where(KnowledgeIndex.collection_name == row.collection,
                                                KnowledgeIndex.identity == row.identity))
    clear_stage(db, row)
    row.credential, row.cleanup_state, row.cleanup_after = None, 'cleaned', None
    audit(db, row.actor_id, 'cleanup', row)


def migration_loop():
    next_clean = 0
    while True:
        try:
            with SessionLocal.begin() as db:
                busy = step(db)
            if time.monotonic() >= next_clean:
                with SessionLocal.begin() as db:
                    cleanup(db)
                next_clean = time.monotonic() + 30
            time.sleep(0.15 if busy else 2)
        except Exception as exc:
            log.warning('Index worker interrupted (%s)', type(exc).__name__)
            time.sleep(5)
