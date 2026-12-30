from app.services.system_logs import observe as observe_event
import hashlib
import logging
from array import array
from tempfile import TemporaryFile
from uuid import uuid5, NAMESPACE_URL

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.models.knowledge import KnowledgeDocument as Document, KnowledgeVersion as Version, KnowledgeChunk as Chunk, utcnow
from . import storage, chunker, parser_registry
from .errors import IngestionError, LeaseLost
from .identity import identity
from app.models.knowledge import KnowledgeAudit
from .job_queue import transaction, advance, succeed, failure

log = logging.getLogger(__name__)


class Ingestion:
    def __init__(self, lease, embedding, store):
        self.lease = lease
        self.embedding = embedding
        self.config = getattr(embedding, 'config', settings)
        self.store = store
        self.batch = []
        self.ocr_pages = {}

    def run(self):
        try:
            with transaction(self.lease) as (db, job):
                action = job.job_type
                self.doc = db.get(Document, job.document_id)
                self.version = db.get(Version, job.version_id)
                db.expunge(self.doc)
                db.expunge(self.version)
            if action == 'delete':
                self.cleanup()
            elif action == 'prune':
                with transaction(self.lease) as (db, job):
                    self.store.require_identity(db)
                    doc = db.scalar(select(Document).where(Document.id==job.document_id).with_for_update())
                    if doc.current_version_id == job.version_id or self.version.status != 'superseded':
                        raise IngestionError('current_version', '不能清理当前版本')
                    self.store.prune(doc.id, job.version_id)
                    db.execute(update(Chunk).where(Chunk.version_id==job.version_id).values(index_status='pruned'))
                    doc.status = 'active'
                    succeed(job)
            else:
                self.prepare()
                if action != 'restore' or not self.verify_history():
                    self.index()
                self.activate()
        except LeaseLost:
            raise
        except IngestionError as exc:
            self.fail(exc)
        except Exception as exc:
            log.error('Job %s interrupted (%s)', self.lease.id, type(exc).__name__)
            self.fail(IngestionError('processing_error', '处理异常，请联系管理员检查数据库、存储及 Worker 日志',
                                     isinstance(exc, (OSError, SQLAlchemyError))))

    def progress(self, step, percent):
        with transaction(self.lease) as (_, job):
            advance(job, step, percent)

    def report_ocr(self, page, total, status, error):
        self.ocr_pages[str(page)] = dict(page=page, status=status, error_message=error)
        with transaction(self.lease) as (db, job):
            advance(job, 'ocr', 15 + int(15 * page / total))
            db.get(Version, job.version_id).processing_metadata = {'ocr_pages': self.ocr_pages}

    @observe_event('ingestion', None, success='completed')
    def prepare(self):
        v = self.version
        path = storage.path_for(v.storage_key)
        if not path.is_file():
            raise IngestionError('file_missing', '找不到原文件，请检查共享文档卷')
        with path.open('rb') as handle:
            if hashlib.file_digest(handle, 'sha256').hexdigest() != v.content_sha256:
                raise IngestionError('file_changed', '原文件校验失败，请重新上传')
        if v.status=='superseded':
            if not v.chunk_count or v.embedding_identity != identity(self.config) or v.index_generation != self.config.qdrant_collection:
                raise IngestionError('restore_identity', '历史索引代际不匹配，请先执行索引迁移')
            with transaction(self.lease) as (db, job):
                self.store.require_identity(db)
                job.steps = {**job.steps, 'parsing':'skipped','ocr':'skipped','cleaning':'skipped','chunking':'skipped'}
            return
        if v.chunk_count:
            # A committed split is immutable, even if tokenizer settings have since changed.
            with transaction(self.lease) as (db, job):
                job.steps = {**job.steps, 'validating': 'succeeded', 'parsing': 'succeeded',
                             'ocr': 'succeeded' if (v.processing_metadata or {}).get('ocr_pages') else 'skipped',
                             'cleaning': 'succeeded', 'chunking': 'succeeded'}
                db.execute(update(Chunk).where(Chunk.version_id == v.id).values(
                    embedding_status='pending', index_status='pending', error_message=None, error_code=None))
            return
        self.progress('parsing', 10)
        blocks = parser_registry.parse(path, v.parser_name, self.report_ocr)
        self.progress('cleaning', 32)
        blocks = chunker.clean(blocks)
        self.progress('chunking', 36)
        params = dict(tokenizer=settings.knowledge_tokenizer, size=settings.knowledge_chunk_size,
                      overlap=settings.knowledge_chunk_overlap)
        if self.config.embedding_chunk_limit:
            params['size'] = min(params['size'], self.config.embedding_chunk_limit)
            params['overlap'] = min(params['overlap'], params['size'] // 4)
        pieces = []
        for piece in chunker.split(blocks, **params):
            if len(pieces) >= settings.knowledge_max_chunks:
                raise IngestionError('too_many_chunks', '分块数超限，请拆分文件后上传')
            pieces.append(piece)
        if not pieces:
            raise IngestionError('empty_document', '未识别到有效文字，请检查文件内容或图片清晰度')
        with transaction(self.lease) as (db, job):
            for index, (content, count, locator) in enumerate(pieces):
                uid = str(uuid5(NAMESPACE_URL, f'mini-paas/document/{v.document_id}/{v.id}/{index}'))
                db.add(Chunk(chunk_uid=uid, qdrant_point_id=uid, document_id=v.document_id, version_id=v.id,
                             chunk_index=index, content=content, token_count=count, source_locator=locator,
                             chunk_metadata={'parser': v.parser_name}, parse_status='succeeded',
                             embedding_status='pending', index_status='pending'))
                if index % 100 == 99:
                    db.flush()
            v.chunk_count = len(pieces)
            version = db.get(Version, v.id)
            version.processing_metadata = {**params, 'ocr_pages': self.ocr_pages}
            version.chunk_count = v.chunk_count
            job.progress_percent = 40

    def batches(self, step, start, weight):
        count = self.version.chunk_count
        size = settings.embedding_batch_size
        for offset in range(0, count, size):
            with transaction(self.lease) as (db, job):
                advance(job, step, start + int(weight * offset/count))
                rows = db.scalars(select(Chunk).where(Chunk.version_id == job.version_id, Chunk.chunk_index >= offset)
                                  .order_by(Chunk.chunk_index).limit(size)).all()
                if len(rows) != min(count-offset, size):
                    raise IngestionError('chunk_count', '数据库分块数量不一致，请检查数据')
                for row in rows:
                    db.expunge(row)
                self.batch = [row.id for row in rows]
            yield rows
            self.batch = []

    def complete_batch(self, **values):
        with transaction(self.lease) as (db, _):
            db.execute(update(Chunk).where(Chunk.id.in_(self.batch)).values(**values))

    def verify_history(self):
        if self.store.count(self.version.id) != self.version.chunk_count:
            return False
        for rows in self.batches('verifying', 50, 45):
            if any(c.index_status!='succeeded' or c.embedding_status!='succeeded' for c in rows):
                return False
            self.store.verify(self.doc, rows)
        with transaction(self.lease) as (_, job):
            job.steps = {**job.steps, 'embedding':'skipped', 'indexing':'skipped'}
        return True

    @observe_event('ingestion', None, success='completed')
    def index(self):
        v = self.version
        with transaction(self.lease) as (db, job):
            advance(job, 'embedding', 41)
            self.store.require_identity(db)
            version = db.get(Version, v.id)
            version.embedding_identity = identity(self.config)
            version.index_generation = self.config.qdrant_collection
            version.embedding_model = self.config.embedding_model
            version.embedding_dimension = self.config.embedding_dimensions
        # Keep only one batch in memory. Retry regenerates the scratch file.
        with TemporaryFile() as scratch:
            for rows in self.batches('embedding', 41, 30):
                vectors = self.embedding.embed([c.content for c in rows])
                for vector in vectors:
                    array('f', vector).tofile(scratch)
                self.complete_batch(embedding_status='succeeded')
            scratch.seek(0)
            self.progress('indexing', 71)
            self.store.ensure(create=False)
            for rows in self.batches('indexing', 72, 17):
                vectors = []
                for _ in rows:
                    values = array('f')
                    values.fromfile(scratch, self.config.embedding_dimensions)
                    vectors.append(values.tolist())
                # Fence this write against a second worker reclaiming the same job.
                with transaction(self.lease) as (db, _):
                    self.store.upsert(self.doc, rows, vectors)
                    db.execute(update(Chunk).where(Chunk.id.in_(self.batch)).values(index_status='succeeded'))
        self.progress('verifying', 90)
        if self.store.count(v.id) != v.chunk_count:
            raise IngestionError('index_count', '向量库分块数量校验失败', True)
        for rows in self.batches('verifying', 91, 7):
            self.store.verify(self.doc, rows)

    @observe_event('ingestion', None, success='completed')
    def activate(self):
        # Persist intent before the two external writes, independently of MySQL activation.
        with transaction(self.lease) as (_, job):
            job.sync_pending = True
        with transaction(self.lease) as (db, job):
            doc = db.scalar(select(Document).where(Document.id == job.document_id).with_for_update())
            version = db.get(Version, job.version_id)
            count = db.scalar(select(func.count(Chunk.id)).where(Chunk.version_id == version.id,
                              Chunk.embedding_status == 'succeeded', Chunk.index_status == 'succeeded'))
            expected = 'superseded' if job.job_type=='restore' else 'processing'
            if (count != version.chunk_count or not count or doc.deleted_at or version.status != expected
                    or doc.current_version_id != job.previous_version_id):
                raise IngestionError('activation_failed', '版本状态或分块校验失败，未切换生效版本')
            old_id = doc.current_version_id
            self.store.mark(version.id, True)
            if old_id:
                db.get(Version, old_id).status = 'superseded'
            if job.lease_until <= utcnow():
                raise LeaseLost
            doc.current_version_id = version.id
            doc.status = version.status = 'active'
            version.activated_at = utcnow()
            job.sync_pending = bool(old_id)
            db.add(KnowledgeAudit(actor_id=job.actor_id, action='activated', document_id=doc.id,
                                  version_id=version.id, details={'previous': old_id}))
            succeed(job)

    def fail(self, exc):
        if exc.code.startswith('embedding_'):
            log.warning('Embedding failed job=%s version=%s batch_size=%d code=%s',
                        self.lease.id, self.version.id, len(self.batch), exc.code)
        with transaction(self.lease) as (db, job):
            if job.job_type == 'ingest' and job.status in ('embedding', 'indexing', 'verifying'):
                column = 'embedding_status' if job.status == 'embedding' else 'index_status'
                query = update(Chunk).where(Chunk.version_id == job.version_id)
                if self.batch:
                    query = query.where(Chunk.id.in_(self.batch))
                db.execute(query.values(**{column: 'failed'}, error_code=exc.code, error_message=str(exc)))
            failure(db, job, exc)

    @observe_event('ingestion', None, success='completed')
    def cleanup(self):
        with transaction(self.lease) as (db, job):
            if not self.doc.deleted_at:
                raise IngestionError('delete_cancelled', '文档未标记删除')
            keys = db.scalars(select(Version.storage_key).where(Version.document_id == job.document_id)).all()
        with transaction(self.lease) as (db, _):
            self.store.require_identity(db)
            self.store.delete(self.doc.id)
        self.progress('cleaning', 60)
        for key in keys:
            storage.remove(key)
        with transaction(self.lease) as (db, job):
            db.get(Document, job.document_id).status = 'deleted'
            succeed(job)
