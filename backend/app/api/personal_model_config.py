"""Owner-only configuration and bounded request parsing."""
import json
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from sqlalchemy import select
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.models import User
from app.services import personal_model_config as configs

router = APIRouter(prefix='/model-services', tags=['personal-model-services'])
MAX_BODY = 16384


def _kind(kind):
    if kind not in configs.KINDS:
        raise HTTPException(404, '模型类型不存在')


@router.get('/personal')
def get_personal(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return {kind:configs.public_config(configs.current(db,user.id,kind),kind) for kind in configs.KINDS}


async def read_payload(request: Request):
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_BODY:
            raise HTTPException(413, '配置内容过大')
    try:
        def invalid_constant(_value): raise ValueError('invalid JSON')
        return json.loads(data.decode('utf-8'), parse_constant=invalid_constant)
    except (ValueError, UnicodeError):
        raise HTTPException(422, '配置内容无效') from None


@router.put('/personal/{kind}')
async def put_personal(kind: str, request: Request, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    _kind(kind)
    payload = await read_payload(request)
    try:
        return await run_in_threadpool(configs.save,db,user.id,kind,payload)
    except configs.ModelConfigError as exc:
        db.rollback()
        raise HTTPException(422 if '加密服务' not in str(exc) else 503, str(exc)) from None
    except Exception:
        db.rollback()
        raise HTTPException(503, '模型配置暂不可用') from None


@router.delete('/personal/{kind}')
def delete_personal(kind: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    _kind(kind)
    try:
        configs.revoke(db,user.id,kind)
    except configs.ModelConfigError:
        db.rollback()
        raise HTTPException(403, '用户不可用') from None
    except Exception:
        db.rollback()
        raise HTTPException(503, '模型配置暂不可用') from None
    return {'status':'deleted'}


@router.post('/personal/{kind}/test')
def test_personal(kind: str, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    """Tests the saved configuration with fixed text; this may incur provider fees."""
    from app.services.model_connection_test import test_connection, ConnectionTestError
    from app.models.model_service import PersonalModelCurrent
    _kind(kind)
    try:
        row = configs.current(db, user.id, kind)
        if row is None:
            raise configs.ModelConfigError('请先保存并启用个人模型配置')
        snapshot = configs.resolve_version(db, user.id, kind, row.id)
        pointer = db.scalar(select(PersonalModelCurrent).where(PersonalModelCurrent.user_id == user.id,
            PersonalModelCurrent.kind == kind).with_for_update().execution_options(populate_existing=True))
        now = datetime.utcnow()
        if pointer is None or pointer.version_id != snapshot.id:
            raise configs.ModelConfigError('模型配置已变化，请重试')
        if pointer.test_after and pointer.test_after > now:
            raise HTTPException(429, '连接测试过于频繁，请稍后重试')
        pointer.test_after = now + timedelta(seconds=10)
        db.commit()
        from app.services.system_logs import emit_event
        fields=dict(resource_id=snapshot.id,resource_type='personal_model_versions',model_kind=kind,model_name=snapshot.model_name)
        try:
            result=test_connection(snapshot)
        except Exception as exc:
            emit_event('model','model_test','failed',error=exc,dependency=kind,**fields)
            raise
        emit_event('model','model_test','succeeded',**fields)
        return result
    except configs.ModelConfigError as exc:
        raise HTTPException(409, str(exc)) from None
    except ConnectionTestError as exc:
        raise HTTPException(422, str(exc)) from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, '模型服务测试暂不可用') from None
