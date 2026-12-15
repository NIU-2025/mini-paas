from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth_dependencies import require_admin
from app.core.config import settings
from app.db.dependencies import get_db
from app.models import User
from app.models.knowledge import DailySnapshot, ReportRun as Run
from app.knowledge.reports import service
from app.knowledge.reports.periods import local, utc

router = APIRouter(prefix='/knowledge/reports', tags=['knowledge'])
DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_admin)]


class Schedule(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['snapshot', 'platform_weekly_report', 'platform_monthly_report']
    start: date


class Action(BaseModel):
    model_config = ConfigDict(extra='forbid')
    generation_attempt: int = Field(strict=True, ge=1)


def enabled():
    if not settings.knowledge_report_enabled:
        raise HTTPException(409, '报告功能尚未启用')


@router.get('')
def reports(db: DB, user: Admin, page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
            scope: Literal['platform','user'] | None = None, target_user_id: int | None = Query(None, gt=0),
            period_start: date | None = None, period_end: date | None = None):
    query = select(Run)
    if scope:
        query = query.where(Run.scope_type == scope)
    if target_user_id:
        query = query.where(Run.scope_id==target_user_id)
    if period_start and period_end and period_start >= period_end:
        raise HTTPException(422, '统计周期无效')
    if period_start:
        query = query.where(Run.period_start >= utc(period_start))
    if period_end:
        query = query.where(Run.period_end <= utc(period_end))
    return {'total':db.scalar(query.with_only_columns(func.count(Run.id))),
            'items':[service.info(r) for r in db.scalars(query.order_by(Run.updated_at.desc(), Run.id.desc())
                                                       .offset((page-1)*page_size).limit(page_size))]}


@router.get('/{run_id}')
def detail(db: DB, user: Admin, run_id: int):
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(404, '任务不存在')
    return service.info(run)


@router.get('/{run_id}/snapshot')
def snapshot(db: DB, user: Admin, run_id: int):
    run = db.get(Run, run_id)
    if not run or run.report_type != 'snapshot':
        raise HTTPException(404, '日快照任务不存在')
    row = db.scalar(select(DailySnapshot).filter_by(
        scope_type=run.scope_type, scope_id=run.scope_id, snapshot_date=local(run.period_start)))
    if row is None:
        raise HTTPException(404, '该任务暂无快照数据')
    return {'snapshot_date': row.snapshot_date, 'scope_type': row.scope_type, 'scope_id': row.scope_id,
            'status': row.status, 'metrics_data': row.metrics_data, 'data_quality': row.data_quality,
            'collected_at': row.collected_at}


@router.post('/enqueue', status_code=202)
def enqueue(db: DB, user: Admin, body: Schedule):
    enabled()
    try:
        result = service.enqueue(db, body.kind, body.start, actor=user.id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    db.commit()
    return result


def change(db, user, run_id, body, regenerate):
    enabled()
    result = service.restart(db, user.id, run_id, regenerate, body.generation_attempt)
    db.commit()
    return result


@router.post('/{run_id}/retry', status_code=202)
def retry(db: DB, user: Admin, run_id: int, body: Action):
    return change(db, user, run_id, body, False)


@router.post('/{run_id}/regenerate', status_code=202)
def regenerate(db: DB, user: Admin, run_id: int, body: Action):
    return change(db, user, run_id, body, True)
