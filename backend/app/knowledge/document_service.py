from dataclasses import asdict
from uuid import uuid4
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.models import User
from app.models.knowledge import KnowledgeAudit, ReportRun
from app.models.knowledge import KnowledgeDocument as Document, KnowledgeVersion as Version, KnowledgeJob as Job, utcnow
from . import storage
from .permission_service import admin, require_document, visible
from .reports.periods import utc, local

STEPS = ('validating', 'parsing', 'ocr', 'cleaning', 'chunking', 'embedding', 'indexing', 'verifying')
TERMINAL = ('succeeded', 'failed', 'cancelled')


def fields(row, names):
    return {key: getattr(row, key) for key in names.split()}


def job_info(job):
    return fields(job, 'id job_uid document_id version_id job_type status current_step steps progress_percent '
                       'attempt_count max_attempts next_attempt_at error_code error_message created_at started_at finished_at')


def version_info(version):
    return {**report_info(version), **fields(version, 'id document_id version_number status original_filename mime_type file_size content_sha256 '
                           'parser_name chunk_count embedding_model embedding_dimension processing_metadata '
                           'error_code error_message created_at activated_at')}


def report_info(version):
    data = version.report_data if version and version.report_data else {}
    generation = data.get('generation', {})
    return dict(quality=data.get('quality'), analysis_status=generation.get('status'),
                generated_at=generation.get('generated_at'), generation_reason=generation.get('reason'))


def document_info(doc, current, job, owner_username, creator_username, latest_chunks):
    return dict(**fields(doc, 'id title description source_type document_type visibility_scope owner_user_id '
                              'current_version_id status created_by created_at updated_at'),
                owner_username=owner_username, creator_username=creator_username,
                current_version=current.version_number if current else None,
                period_start=local(doc.report_period_start), period_end=local(doc.report_period_end), **report_info(current),
                chunk_count=current.chunk_count if current else (latest_chunks or 0), job=job_info(job) if job else None)


def document_rows(query):
    creator = aliased(User)
    processed = aliased(Version)
    last = select(func.max(Job.id)).where(Job.document_id == Document.id).correlate(Document).scalar_subquery()
    return (query.add_columns(Version, Job, User.username, creator.username, processed.chunk_count)
            .outerjoin(Version, Version.id == Document.current_version_id)
            .outerjoin(Job, Job.id == last)
            .outerjoin(processed, processed.id == Job.version_id)
            .outerjoin(User, User.id == Document.owner_user_id)
            .outerjoin(creator, creator.id == Document.created_by))


def document_detail(db, user, doc_id):
    row = db.execute(document_rows(visible(user).where(Document.id == doc_id))).one_or_none()
    if row is None:
        raise HTTPException(404, '文档不存在或无权访问')
    return document_info(*row)


def list_documents(db, user, page, page_size, owner, scope, source, kind, start=None, end=None, creator=''):
    query = visible(user)
    if start and end and start >= end:
        raise HTTPException(422, '统计周期无效')
    if start:
        query = query.where(Document.report_period_start >= utc(start))
    if end:
        query = query.where(Document.report_period_end <= utc(end))
    if source:
        query = query.where(Document.source_type == source)
    if kind:
        query = query.where(Document.document_type == kind)
    if admin(user):
        if creator:
            query = query.where(Document.created_by.in_(select(User.id).where(User.username == creator)))
        if owner:
            query = query.where(Document.owner_user_id.in_(select(User.id).where(User.username == owner)))
        if scope:
            query = query.where(Document.visibility_scope == scope)
    counts = dict(db.execute(query.with_only_columns(Document.status, func.count()).group_by(Document.status)).all())
    total = sum(counts.values())
    results = db.execute(document_rows(query).order_by(Document.id.desc()).offset((page-1)*page_size).limit(page_size))
    return {'items': [document_info(*row) for row in results], 'total': total, 'stats': {**counts, 'total': total}}


def latest(db, doc_id):
    return db.scalar(select(Job).where(Job.document_id == doc_id).order_by(Job.id.desc()).limit(1).with_for_update())


def create_job(db, doc, version, job_type='ingest', actor_id=None):
    from .platform_index import permit_write
    permit_write(db)
    job = Job(document_id=doc.id, version_id=version.id, job_type=job_type,
              job_uid=str(uuid4()), status='queued', current_step='queued',
              actor_id=actor_id, previous_version_id=doc.current_version_id,
              steps={name: 'pending' for name in (STEPS if job_type in ('ingest','restore') else ('cleaning',))},
              max_attempts=settings.knowledge_max_attempts)
    db.add(job)
    db.flush()
    return job


def enqueue(db, doc, version, job_type='ingest', actor_id=None):
    job = create_job(db, doc, version, job_type, actor_id)
    result = job_info(job)
    db.commit()
    return result


def upload(db, user, file, doc_id=None, title='', description='', kind='technical_document'):
    from .platform_index import permit_write
    permit_write(db)
    if doc_id is not None:
        require_document(db, user, doc_id)
    db.scalar(select(User.id).where(User.id==user.id).with_for_update())
    recent = select(func.count(Job.id)).where(Job.actor_id==user.id, Job.job_type=='ingest',
                     Job.created_at >= utcnow()-timedelta(hours=1))
    if db.scalar(recent) >= settings.knowledge_uploads_per_hour:
        raise HTTPException(429, '本小时上传次数已达上限，请稍后再试')
    usage = db.scalar(select(func.sum(Version.file_size)).join(Document).where(
        Document.created_by==user.id, Document.status!='deleted')) or 0
    if usage + (file.size or 0) > settings.knowledge_capacity_mb*1024**2:
        raise HTTPException(413, '个人文档容量已满，请清理文档')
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
            if doc.source_type == 'report':
                raise HTTPException(403, '自动报告只能通过报告任务重新生成')
            if doc.status == 'processing':
                raise HTTPException(409, '请等待当前版本处理结束')
            number = 1 + db.scalar(select(Version.version_number).where(Version.document_id == doc.id)
                                   .order_by(Version.version_number.desc()).limit(1).with_for_update())
            doc.status = 'processing'
        version = Version(**asdict(stored), document_id=doc.id, version_number=number, status='processing')
        db.add(version)
        db.flush()
        result = job_info(create_job(db, doc, version, actor_id=user.id))
    except Exception:
        db.rollback()
        storage.remove(stored.storage_key)
        raise
    db.commit()
    return result


def require_job(db, user, job_id):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, '任务不存在或无权访问')
    require_document(db, user, job.document_id, include_deleted=job.job_type == 'delete')
    return job


def retry(db, user, job_id):
    from .platform_index import permit_write
    permit_write(db)
    job = require_job(db, user, job_id)
    doc = require_document(db, user, job.document_id, lock=True, include_deleted=job.job_type == 'delete')
    if doc.source_type == 'report' and (not admin(user) or job.job_type == 'ingest'):
        raise HTTPException(403, '请由管理员在报告任务中重试')
    if latest(db, doc.id).id != job.id or job.status != 'failed':
        raise HTTPException(409, '只能重试最近一次失败的任务')
    version = db.get(Version, job.version_id)
    if job.job_type == 'prune' and not admin(user):
        raise HTTPException(403, '需要管理员权限')
    if job.job_type in ('restore','prune'):
        if version.status != 'superseded' or doc.current_version_id == version.id:
            raise HTTPException(409, '历史版本状态已改变')
        doc.status = 'processing'
    if job.job_type == 'ingest':
        if version.status != 'failed' or doc.current_version_id == version.id:
            raise HTTPException(409, '版本状态已改变')
        doc.status = version.status = 'processing'
        version.error_code = version.error_message = None
    return enqueue(db, doc, version, job.job_type, user.id)


def history_action(db, user, doc_id, version_id, action):
    from .platform_index import permit_write
    permit_write(db)
    doc = require_document(db, user, doc_id, lock=True)
    if not admin(user) and (action == 'prune' or doc.source_type != 'upload'):
        raise HTTPException(403, '没有操作权限')
    version = db.scalar(select(Version).where(Version.id==version_id, Version.document_id==doc.id).with_for_update())
    if not version:
        raise HTTPException(404, '找不到版本')
    last = latest(db, doc.id)
    if last and last.job_type==action and last.version_id==version.id and last.status!='failed':
        return job_info(last)
    if doc.status == 'processing' or version.status != 'superseded' or not version.activated_at:
        raise HTTPException(409, '只能选择已成功入库的历史版本，请等待当前任务完成')
    if doc.report_run_id and db.scalar(select(ReportRun.status).where(
            ReportRun.id==doc.report_run_id)) not in ('succeeded','failed'):
        raise HTTPException(409, '请等待报告任务完成')
    db.add(KnowledgeAudit(action=action, actor_id=user.id, document_id=doc.id, version_id=version.id))
    doc.status = 'processing'
    return enqueue(db, doc, version, action, user.id)


def soft_delete(db, user, doc_id):
    from .platform_index import permit_write
    permit_write(db)
    doc = require_document(db, user, doc_id, lock=True)
    if doc.source_type == 'report' and not admin(user):
        raise HTTPException(403, '个人报告仅供阅读')
    if doc.status == 'processing':
        raise HTTPException(409, '请等待当前版本处理结束后再删除')
    doc.deleted_at = utcnow()
    db.add(KnowledgeAudit(action='delete', actor_id=user.id, document_id=doc.id))
    doc.status = 'deleting'
    return enqueue(db, doc, db.get(Version, latest(db, doc.id).version_id), 'delete', user.id)
