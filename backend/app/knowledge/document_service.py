from dataclasses import asdict
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, func

from app.core.config import settings
from app.models import User
from app.models.knowledge import KnowledgeDocument as Document, KnowledgeVersion as Version, KnowledgeJob as Job, utcnow
from . import storage
from .permission_service import admin, require_document, visible

STEPS = ('validating', 'parsing', 'ocr', 'cleaning', 'chunking', 'embedding', 'indexing', 'verifying')
TERMINAL = ('succeeded', 'failed', 'cancelled')


def fields(row, names):
    return {key: getattr(row, key) for key in names.split()}


def job_info(job):
    return fields(job, 'id job_uid document_id version_id job_type status current_step steps progress_percent '
                       'attempt_count max_attempts next_attempt_at error_code error_message created_at started_at finished_at')


def version_info(version):
    return fields(version, 'id document_id version_number status original_filename mime_type file_size content_sha256 '
                           'parser_name chunk_count embedding_model embedding_dimension processing_metadata '
                           'error_code error_message created_at activated_at')


def document_info(doc, current, job, username):
    return dict(**fields(doc, 'id title description source_type document_type visibility_scope owner_user_id '
                              'current_version_id status created_by created_at updated_at'),
                owner_username=username, current_version=current.version_number if current else None,
                chunk_count=current.chunk_count if current else 0, job=job_info(job) if job else None)


def list_documents(db, user, page, page_size, owner, scope, source, kind):
    query = visible(user)
    if admin(user):
        if owner:
            query = query.where(Document.owner_user_id.in_(select(User.id).where(User.username == owner)))
        for column, value in [(Document.visibility_scope, scope), (Document.source_type, source),
                              (Document.document_type, kind)]:
            if value:
                query = query.where(column == value)
    counts = dict(db.execute(query.with_only_columns(Document.status, func.count()).group_by(Document.status)).all())
    total = sum(counts.values())
    last = (select(func.max(Job.id)).where(Job.document_id == Document.id).correlate(Document).scalar_subquery())
    results = db.execute(query.add_columns(Version, Job, User.username)
                         .outerjoin(Version, Version.id == Document.current_version_id)
                         .outerjoin(Job, Job.id == last).outerjoin(User, User.id == Document.owner_user_id)
                         .order_by(Document.id.desc()).offset((page-1)*page_size).limit(page_size))
    return {'items': [document_info(*row) for row in results], 'total': total, 'stats': {**counts, 'total': total}}


def latest(db, doc_id):
    return db.scalar(select(Job).where(Job.document_id == doc_id).order_by(Job.id.desc()).limit(1).with_for_update())


def enqueue(db, doc, version, job_type='ingest'):
    job = Job(document_id=doc.id, version_id=version.id, job_type=job_type,
              job_uid=str(uuid4()), status='queued', current_step='queued',
              steps={name: 'pending' for name in (STEPS if job_type == 'ingest' else ('cleaning',))},
              max_attempts=settings.knowledge_max_attempts)
    db.add(job)
    db.flush()
    result = job_info(job)
    db.commit()
    return result


def upload(db, user, file, doc_id=None, title='', description='', kind='technical_document'):
    if doc_id is not None:
        require_document(db, user, doc_id)
    stored = storage.save(file)
    try:
        if doc_id is None:
            platform = admin(user)
            doc = Document(title=title.strip() or stored.original_filename, description=description.strip(),
                           source_type='upload', document_type=kind, status='processing', created_by=user.id,
                           visibility_scope='platform' if platform else 'user', owner_user_id=None if platform else user.id)
            db.add(doc)
            db.flush()
            number = 1
        else:
            doc = require_document(db, user, doc_id, lock=True)
            if doc.status == 'processing':
                raise HTTPException(409, '请等待当前版本处理结束')
            number = 1 + db.scalar(select(Version.version_number).where(Version.document_id == doc.id)
                                   .order_by(Version.version_number.desc()).limit(1).with_for_update())
            doc.status = 'processing'
        version = Version(**asdict(stored), document_id=doc.id, version_number=number, status='processing')
        db.add(version)
        db.flush()
        return enqueue(db, doc, version)
    except Exception:
        db.rollback()
        storage.remove(stored.storage_key)
        raise


def require_job(db, user, job_id):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, '任务不存在或无权访问')
    require_document(db, user, job.document_id, include_deleted=job.job_type == 'delete')
    return job


def retry(db, user, job_id):
    job = require_job(db, user, job_id)
    doc = require_document(db, user, job.document_id, lock=True, include_deleted=job.job_type == 'delete')
    if latest(db, doc.id).id != job.id or job.status != 'failed':
        raise HTTPException(409, '只能重试最近一次失败的任务')
    version = db.get(Version, job.version_id)
    if job.job_type == 'ingest':
        doc.status = version.status = 'processing'
        version.error_code = version.error_message = None
    return enqueue(db, doc, version, job.job_type)


def soft_delete(db, user, doc_id):
    doc = require_document(db, user, doc_id, lock=True)
    if doc.status == 'processing':
        raise HTTPException(409, '请等待当前版本处理结束后再删除')
    doc.deleted_at = utcnow()
    doc.status = 'deleting'
    return enqueue(db, doc, db.get(Version, latest(db, doc.id).version_id), 'delete')
