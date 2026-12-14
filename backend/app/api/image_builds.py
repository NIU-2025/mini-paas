from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import UUID4
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth_dependencies import require_admin
from app.db.dependencies import get_db
from app.core.config import settings
from app.models import ImageBuildTask, OperationAudit, User
from app.schemas.image_build import BuildSpec
from app.services import image_build_service as builds
from app.services.image_build_registry import BuildError
from app.services.image_build_spec_service import capabilities

router = APIRouter(prefix='/admin', tags=['image-builds'])
Admin = Annotated[User, Depends(require_admin)]
Database = Annotated[Session, Depends(get_db)]


def persist(db, callback):
    try:
        result = callback()
        db.commit()
        return result
    except BuildError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '任务已变化，请刷新构建任务') from None


@router.get('/image-build-capabilities')
def available(admin: Admin):
    return capabilities()


@router.post('/image-builds/plan')
def plan(spec: BuildSpec, admin: Admin, db: Database):
    return persist(db, lambda: builds.plan(db, admin, spec))


@router.get('/image-builds')
def tasks(admin: Admin, db: Database, page: int = Query(1, ge=1)):
    rows = db.scalars(select(ImageBuildTask).order_by(ImageBuildTask.id.desc()).offset((page - 1) * 20).limit(20))
    return {'items': [builds.task_info(task) for task in rows], 'page': page}


def find(db, task_id):
    task = db.get(ImageBuildTask, task_id)
    if not task:
        raise HTTPException(404, '任务不存在')
    return task


@router.get('/image-builds/{task_id}')
def details(task_id: int, admin: Admin, db: Database):
    task = find(db, task_id)
    op = db.scalar(select(OperationAudit).where(OperationAudit.operation_id == task.operation_id))
    return {**builds.task_info(task, True), 'preview': op.request_payload['build_preview'],
            'expires_at': op.expires_at, 'can_manage': task.created_by == admin.id,
            'can_retry': bool(task.cleaned_at and task.status == 'failed' and
                              task.attempt_count < settings.build_max_attempts)}


@router.get('/image-builds/{task_id}/status')
def status(task_id: int, admin: Admin, db: Database):
    return builds.task_info(find(db, task_id))


@router.get('/image-builds/{task_id}/logs')
def logs(task_id: int, admin: Admin, db: Database, live: bool = False):
    task = find(db, task_id)
    if live and task.status in ('building', 'pushing'):
        from app.services.image_build_executor import Executor, RegistryCheckError
        try:
            executor = Executor()
            job = executor.read(task)
            if job:
                return {'logs': executor.logs(job, limit=262144)}
        except RegistryCheckError as exc:
            return {'logs': str(exc)}
        except Exception:
            raise HTTPException(503, '暂时无法获取实时日志，请稍后重试') from None
    return {'logs': task.log_tail or ''}


def transition(action):
    def submit(task_id: int, operation_id: UUID4, admin: Admin, db: Database):
        return persist(db, lambda: builds.task_info(builds.decide(db, admin, task_id, action, str(operation_id))))
    submit.__name__ = action + '_image_build'
    return submit


for decision in ('confirm', 'reject', 'retry'):
    router.add_api_route('/image-builds/{task_id}/' + decision, transition(decision), methods=['POST'])
