from datetime import datetime, timedelta, timezone
from math import ceil
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import require_admin
from app.agent.tools.platform import build_registry
from app.agent.observability import fetch_metrics, fetch_trace, trace_summary
from app.core.config import settings
from app.db.dependencies import get_db
from app.models import User
from app.models.agent import AgentRun, AgentToolExecution, OperationAudit
from app.services.operation_service import operation_info

router = APIRouter(prefix='/admin/agent')


@router.get('/operation-audits')
def operation_audits(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     user_id: int | None = Query(None, gt=0), action: str | None = Query(None, max_length=16),
                     status: str | None = Query(None, max_length=24),
                     admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    query = select(OperationAudit)
    if user_id is not None:
        query = query.where(OperationAudit.actor_user_id == user_id)
    if action:
        query = query.where(OperationAudit.action_type == action)
    if status:
        query = query.where(OperationAudit.execution_status == status)
    rows = db.scalars(query.order_by(OperationAudit.created_at.desc(), OperationAudit.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [{**operation_info(row), 'actor_user_id': row.actor_user_id,
                       'actor_name': row.actor_name_snapshot} for row in rows], 'page': page, 'page_size': page_size}


@router.get('/operation-audits/{operation_id}')
def operation_audit_detail(operation_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id)).first()
    if operation is None:
        raise HTTPException(status_code=404, detail='操作不存在')
    return {**operation_info(operation), 'actor_user_id': operation.actor_user_id,
            'actor_name': operation.actor_name_snapshot}


def _period(days):
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)


@router.get('/metrics')
def metrics(days: int = Query(7, ge=1, le=90), admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    since = _period(days)
    total, succeeded, failed, average, samples = db.execute(select(
        func.count(AgentRun.id),
        func.coalesce(func.sum(case((AgentRun.status == 'succeeded', 1), else_=0)), 0),
        func.coalesce(func.sum(case((AgentRun.status == 'failed', 1), else_=0)), 0),
        func.avg(AgentRun.duration_ms), func.count(AgentRun.duration_ms))
        .where(AgentRun.created_at >= since)).one()
    p95 = None
    if samples >= 20:
        p95 = db.scalar(select(AgentRun.duration_ms).where(AgentRun.created_at >= since,
            AgentRun.duration_ms.is_not(None)).order_by(AgentRun.duration_ms)
            .offset(ceil(samples * .95) - 1).limit(1))
    tool_count = db.scalar(select(func.count()).select_from(AgentToolExecution).where(AgentToolExecution.created_at >= since))
    denied = db.scalar(select(func.count()).select_from(AgentToolExecution).where(
        AgentToolExecution.created_at >= since, AgentToolExecution.authorization_status == 'denied'))
    tool_succeeded = db.scalar(select(func.count()).select_from(AgentToolExecution).where(
        AgentToolExecution.created_at >= since, AgentToolExecution.execution_status == 'succeeded'))
    external = fetch_metrics(days)
    return {'period_days': days, 'runs': total, 'succeeded': succeeded, 'failed': failed,
            'average_duration_ms': float(average) if average is not None else None,
            'p95_duration_ms': p95,
            'tool_calls': tool_count, 'tool_succeeded': tool_succeeded, 'tool_denied': denied,
            'tokens': external['tokens'], 'cost': external['cost'], 'usd_to_cny_rate': settings.usd_to_cny_rate,
            'langfuse_status': external['status'], 'langfuse_updated_at': external['updated_at']}


def _run_info(run):
    return {'id': run.id, 'user_id': run.user_id, 'conversation_id': run.conversation_id, 'status': run.status,
            'model_name': run.model_name, 'prompt_version': run.prompt_version, 'trace_id': run.trace_id,
            'error_code': run.error_code, 'duration_ms': run.duration_ms, 'created_at': run.created_at}


@router.get('/runs')
def runs(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
         admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.execute(select(AgentRun, User.username).outerjoin(User, User.id == AgentRun.user_id)
                      .order_by(AgentRun.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [{**_run_info(run), 'username': username} for run, username in rows],
            'page': page, 'page_size': page_size}


@router.get('/runs/{run_id}')
def run_detail(run_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return _run_info(run)


@router.get('/runs/{run_id}/trace')
def run_trace(run_id: str, cursor: str | None = Query(None, max_length=512),
              admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    result = (fetch_trace(run.trace_id, cursor) if run.trace_id else
              {'status': 'unavailable', 'items': [], 'cursor': None, 'updated_at': None})
    summary_trace_id = run.trace_id if result['status'] == 'available' else None
    return {**result, 'summary': trace_summary(summary_trace_id, run.duration_ms)}


@router.get('/tool-executions')
def tool_executions(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                    user_id: int | None = Query(None, gt=0), tool_name: str | None = Query(None, max_length=100),
                    status: str | None = Query(None, max_length=20), days: int = Query(7, ge=1, le=90),
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    query = select(AgentToolExecution).where(AgentToolExecution.created_at >= _period(days))
    if user_id is not None:
        query = query.where(AgentToolExecution.user_id == user_id)
    if tool_name:
        query = query.where(AgentToolExecution.tool_name == tool_name)
    if status:
        query = query.where(AgentToolExecution.execution_status == status)
    rows = db.scalars(query.order_by(AgentToolExecution.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [{'id': row.id, 'run_id': row.run_id, 'user_id': row.user_id, 'tool_name': row.tool_name,
        'arguments': row.arguments, 'authorization_status': row.authorization_status,
        'execution_status': row.execution_status, 'result_summary': row.result_summary,
        'error_code': row.error_code, 'duration_ms': row.duration_ms, 'created_at': row.created_at} for row in rows],
        'page': page, 'page_size': page_size}


@router.get('/tools')
def tools(admin: User = Depends(require_admin)):
    return [{'name': tool.name, 'description': tool.description, 'allowed_roles': sorted(tool.allowed_roles),
             'resource_scope': tool.resource_scope, 'risk_level': tool.risk_level, 'enabled': tool.enabled}
            for tool in build_registry().visible({'admin', 'user'})]
