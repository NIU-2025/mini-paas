from typing import Annotated, Literal
from datetime import date

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.models import User
from app.models.knowledge import KnowledgeChunk as Chunk, KnowledgeVersion as Version, KnowledgeJob as Job
from app.knowledge import document_service as service, storage
from app.knowledge.permission_service import require_document
from app.knowledge.search_schema import Search, AdminSearch
from app.knowledge.permission_service import admin
from pydantic import ValidationError

router = APIRouter(prefix='/knowledge', tags=['knowledge'])
DB = Annotated[Session, Depends(get_db)]
Actor = Annotated[User, Depends(authenticated_user)]
Page = Annotated[int, Query(ge=1)]
Size = Annotated[int, Query(ge=1, le=100)]


@router.post('/search')
def search(body: dict, db: DB, user: Actor):
    from app.knowledge.retriever import KnowledgeRetriever
    try:
        args = (AdminSearch if admin(user) else Search).model_validate(body)
    except ValidationError:
        raise HTTPException(422, '请检查检索条件、权限范围和日期') from None
    result = KnowledgeRetriever(db, user).search(args)
    if result['status'] == 'forbidden':
        raise HTTPException(403, '没有权限查询指定范围')
    return result


def require_version(db, doc_id, version_id):
    version = db.get(Version, version_id) if version_id else None
    if not version or version.document_id != doc_id:
        raise HTTPException(404, '找不到该文档版本')
    return version


@router.post('/documents', status_code=202)
def create(db: DB, user: Actor, file: UploadFile, title: str = Form('', max_length=255),
           description: str = Form('', max_length=1000),
           document_type: Literal['technical_document', 'manual'] = Form('technical_document')):
    return service.upload(db, user, file, title=title, description=description, kind=document_type)


@router.post('/documents/{doc_id}/versions', status_code=202)
def update(doc_id: int, file: UploadFile, db: DB, user: Actor):
    return service.upload(db, user, file, doc_id=doc_id)


@router.post('/documents/{doc_id}/versions/{version_id}/restore', status_code=202)
def restore(db: DB, user: Actor, doc_id: int, version_id: int):
    return service.history_action(db, user, doc_id, version_id, 'restore')


@router.post('/documents/{doc_id}/versions/{version_id}/prune', status_code=202)
def prune(db: DB, user: Actor, doc_id: int, version_id: int):
    return service.history_action(db, user, doc_id, version_id, 'prune')


@router.get('/documents')
def documents(db: DB, user: Actor, page: Page = 1, page_size: Size = 10, owner: str = '',
              visibility_scope: str = '', source_type: str = '', document_type: str = '',
              period_start: date | None = None, period_end: date | None = None):
    return service.list_documents(db, user, page, page_size, owner, visibility_scope, source_type, document_type,
                                  period_start, period_end)


@router.get('/documents/{doc_id}/versions/{version_id}/preview')
def preview(doc_id: int, version_id: int, db: DB, user: Actor):
    import hashlib
    from fastapi.responses import PlainTextResponse
    doc = require_document(db, user, doc_id)
    version = require_version(db, doc.id, version_id)
    path = storage.path_for(version.storage_key)
    if (doc.source_type != 'report' or version.mime_type != 'text/markdown' or not path.is_file()
            or path.stat().st_size > 2*1024**2):
        raise HTTPException(404, '此版本无法预览')
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != version.content_sha256:
        raise HTTPException(409, '原文件校验失败')
    return PlainTextResponse(body, headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})


@router.get('/documents/{doc_id}')
def detail(doc_id: int, db: DB, user: Actor):
    doc = require_document(db, user, doc_id)
    job = db.scalar(select(Job).where(Job.document_id == doc.id).order_by(Job.id.desc()).limit(1))
    current = db.get(Version, doc.current_version_id) if doc.current_version_id else None
    owner = db.get(User, doc.owner_user_id) if doc.owner_user_id else None
    return service.document_info(doc, current, job, owner.username if owner else None)


@router.get('/documents/{doc_id}/versions')
def versions(doc_id: int, db: DB, user: Actor):
    require_document(db, user, doc_id)
    query = select(Version).where(Version.document_id == doc_id).order_by(Version.version_number.desc())
    return [service.version_info(v) for v in db.scalars(query)]


@router.get('/documents/{doc_id}/versions/{version_id}/chunks')
def chunks(doc_id: int, version_id: int, db: DB, user: Actor, page: Page = 1, page_size: Size = 10):
    require_document(db, user, doc_id)
    require_version(db, doc_id, version_id)
    query = select(Chunk).where(Chunk.document_id == doc_id, Chunk.version_id == version_id)
    rows = db.scalars(query.order_by(Chunk.chunk_index).offset((page-1)*page_size).limit(page_size))
    return {'total': db.scalar(query.with_only_columns(func.count(Chunk.id))),
            'items': [service.fields(row, 'chunk_uid chunk_index content token_count source_locator parse_status '
                                          'embedding_status index_status error_code error_message') for row in rows]}


@router.get('/documents/{doc_id}/download')
def download(doc_id: int, db: DB, user: Actor, version_id: int | None = None):
    doc = require_document(db, user, doc_id)
    version = require_version(db, doc.id, version_id if version_id is not None else doc.current_version_id)
    path = storage.path_for(version.storage_key)
    if not path.is_file() or path.stat().st_size != version.file_size:
        raise HTTPException(404, '原文件不可用，请联系管理员检查文档卷')
    return FileResponse(path, filename=version.original_filename, media_type='application/octet-stream',
                        headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.delete('/documents/{doc_id}', status_code=202)
def delete(doc_id: int, db: DB, user: Actor):
    return service.soft_delete(db, user, doc_id)


@router.get('/jobs/{job_id}')
def job(job_id: int, db: DB, user: Actor):
    return service.job_info(service.require_job(db, user, job_id))


@router.post('/jobs/{job_id}/retry', status_code=202)
def retry(job_id: int, db: DB, user: Actor):
    return service.retry(db, user, job_id)
