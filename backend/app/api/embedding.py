"""Platform configuration. All mutations require an authenticated administrator."""
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user, require_admin
from app.api.personal_model_config import read_payload
from app.db.dependencies import get_db
from app.models import User
from app.models.knowledge import utcnow
from app.models.embedding import Generation, IndexControl
from app.knowledge import index_admin as service
from app.knowledge.permission_service import admin
from app.knowledge.platform_index import control, config_for
from app.knowledge.errors import IngestionError
from app.services.personal_model_config import ModelConfigError

router = APIRouter(prefix='/model-services/embedding', tags=['platform-embedding'])
DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_admin)]
Space = Annotated[int, Field(ge=1, le=10**10)]


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID = Field(default_factory=uuid4)
    protocol: Literal['openai_embeddings'] = 'openai_embeddings'
    adopt: bool = False
    endpoint: str = Field('', max_length=1024)
    model: str = Field('', max_length=255)
    revision: str = Field('default', max_length=128)
    dimensions: int | None = Field(None, ge=1, le=65536)
    chunk_limit: int | None = Field(None, ge=16, le=65536)
    api_key: str = Field('', max_length=8192, repr=False)
    free_mib: Space | None = None


@router.get('')
def status(db: DB, user: User = Depends(authenticated_user)):
    state = db.get(IndexControl, 1)
    active = db.get(Generation, state.active_id) if state.active_id else None
    ready = False
    try:
        if active:
            service.check_index(db, config_for(active))
            ready = True
    except (IngestionError, ModelConfigError):
        pass
    result = dict(configured=ready, frozen=state.frozen)
    if admin(user):
        history = db.scalars(select(Generation).where(Generation.status != 'draft')
            .order_by(Generation.id.desc()).limit(20)).all()
        result.update(active=service.public(active), job_id=state.job_id, cancelling=state.cancel,
                      history=[service.public(item) for item in history])
    return result


def action(db, callback):
    try:
        result = callback()
        db.commit()
        return result
    except (ModelConfigError, IngestionError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from None
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(503, '向量服务、集合或数据库暂不可用，请检查配置后重试') from None


@router.post('/test')
@router.post('/preview')
def preview(db: DB, user: Admin, request: Request, payload=Depends(read_payload)):
    try:
        body = Proposal.model_validate(payload)
    except ValidationError:
        raise HTTPException(422, '请检查模型、协议、版本、维度及空间参数') from None
    actor = user.id

    def run():
        state = control(db, exclusive=True)
        previous = db.scalar(select(Generation).where(Generation.request_id == str(body.request_id)))
        if previous and previous.actor_id == actor:
            return service.public(previous)
        if state.test_after and state.test_after > utcnow():
            raise HTTPException(429, '测试请求过于频繁，请稍后重试')
        state.test_after = utcnow() + timedelta(seconds=3)
        db.commit()
        if request.url.path.endswith('/test'):
            cfg, _, _ = service.prepare(db, body)
            db.rollback()
            return {'dimensions':len(service.probe(cfg))}
        return service.preview(db, actor, body)
    return action(db, run)


@router.post('/{generation_id}/{operation}')
def change(generation_id: int, operation: Literal['confirm','cancel','retry','cleanup'], db: DB, user: Admin,
           free_mib: Space | None = None):
    actor = user.id

    def run():
        if operation == 'confirm':
            return service.submit(db, actor, generation_id, free_mib)
        state = control(db, exclusive=True)
        if operation == 'cancel' and state.job_id == generation_id:
            state.cancel = True
            service.audit(db, actor, 'cancel', db.get(Generation, generation_id))
            return {'status':'cancelling'}
        if state.job_id == generation_id or state.active_id == generation_id:
            raise ModelConfigError('不能对当前代际执行该操作')
        row = db.scalar(select(Generation).where(Generation.id == generation_id).with_for_update())
        if not row:
            raise HTTPException(404, '迁移任务不存在')
        if operation == 'retry' and row.status in ('failed','cancelled'):
            if state.job_id or row.source_id != state.active_id or not row.credential:
                raise ModelConfigError('配置已变化或临时索引已清理，请重新预览')
            if state.active_id and db.get(Generation, state.active_id).key_version + 1 != row.key_version:
                raise ModelConfigError('平台密钥已更新，请重新预览')
            if row.mode != 'adopt':
                service.capacity(max(0, service.totals(db)[1] - row.done_chunks), row.dimensions, free_mib)
            else:
                if row.identity != service.identity(service.settings):
                    raise ModelConfigError('原配置已变化，请重新预览')
                row.collection = service.settings.qdrant_collection
            row.status, row.next_at, row.attempts = 'queued', utcnow(), 0
            row.finished_at = row.error = row.cleanup_after = row.cleanup_state = None
            state.job_id, state.cancel = row.id, False
        elif (operation == 'cleanup' and row.status in ('retired','failed','cancelled')
              and row.cleanup_state in ('retained','pending','retry') and (row.mode != 'adopt' or row.owned)):
            if row.cleanup_after and row.cleanup_after > utcnow() and row.status == 'retired':
                raise ModelConfigError('旧代际仍在保留期内')
            row.cleanup_state, row.cleanup_after = 'pending', utcnow()
        else:
            raise ModelConfigError('任务状态已变化，请刷新')
        service.audit(db, actor, operation, row)
        return service.public(row)
    return action(db, run)
