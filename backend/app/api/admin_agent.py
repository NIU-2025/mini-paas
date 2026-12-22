from datetime import datetime, timedelta, timezone
from math import ceil
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import require_admin
from app.agent.tools.platform import build_registry
from app.agent.observability import fetch_metrics
from app.agent.monitoring import run_info, run_page, trace_detail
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
    conditions = []
    if user_id is not None:
        conditions.append(OperationAudit.actor_user_id == user_id)
    if action:
        conditions.append(OperationAudit.action_type == action)
    if status:
        conditions.append(OperationAudit.execution_status == status)
    query = select(OperationAudit).where(*conditions)
    total = db.scalar(select(func.count()).select_from(OperationAudit).where(*conditions)) or 0
    rows = db.scalars(query.order_by(OperationAudit.created_at.desc(), OperationAudit.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [{**operation_info(row), 'actor_user_id': row.actor_user_id,
                       'actor_name': row.actor_name_snapshot} for row in rows],
            'page': page, 'page_size': page_size, 'total': total}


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
    total, succeeded, failed, partial, average, samples = db.execute(select(
        func.count(AgentRun.id),
        func.coalesce(func.sum(case((AgentRun.status == 'succeeded', 1), else_=0)), 0),
        func.coalesce(func.sum(case((AgentRun.status == 'failed', 1), else_=0)), 0),
        func.coalesce(func.sum(case((AgentRun.status == 'partial', 1), else_=0)), 0),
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
    return {'period_days': days, 'runs': total, 'succeeded': succeeded, 'failed': failed, 'partial': partial,
            'average_duration_ms': float(average) if average is not None else None,
            'p95_duration_ms': p95,
            'tool_calls': tool_count, 'tool_succeeded': tool_succeeded, 'tool_denied': denied,
            'tokens': external['tokens'], 'cost': external['cost'], 'usd_to_cny_rate': settings.usd_to_cny_rate,
            'langfuse_status': external['status'], 'langfuse_updated_at': external['updated_at']}


@router.get('/runs')
def runs(page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
         admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return run_page(db, page, page_size, owner_id=None)


@router.get('/runs/{run_id}')
def run_detail(run_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return run_info(run)


@router.get('/runs/{run_id}/trace')
def run_trace(run_id: str, cursor: str | None = Query(None, max_length=512),
              admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return trace_detail(run, cursor)


@router.get('/tool-executions')
def tool_executions(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                    user_id: int | None = Query(None, gt=0), tool_name: str | None = Query(None, max_length=100),
                    status: str | None = Query(None, max_length=20), days: int = Query(7, ge=1, le=90),
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    conditions = [AgentToolExecution.created_at >= _period(days)]
    if user_id is not None:
        conditions.append(AgentToolExecution.user_id == user_id)
    if tool_name:
        conditions.append(AgentToolExecution.tool_name == tool_name)
    if status:
        conditions.append(AgentToolExecution.execution_status == status)
    query = select(AgentToolExecution).where(*conditions)
    total = db.scalar(select(func.count()).select_from(AgentToolExecution).where(*conditions)) or 0
    rows = db.scalars(query.order_by(AgentToolExecution.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [{'id': row.id, 'run_id': row.run_id, 'user_id': row.user_id, 'tool_name': row.tool_name,
        'arguments': row.arguments, 'authorization_status': row.authorization_status,
        'execution_status': row.execution_status, 'result_summary': row.result_summary,
        'error_code': row.error_code, 'duration_ms': row.duration_ms, 'created_at': row.created_at} for row in rows],
        'page': page, 'page_size': page_size, 'total': total}


@router.get('/tools')
def tools(request: Request, admin: User = Depends(require_admin)):
    status = getattr(request.app.state, 'checkpoint_status', 'disabled')
    enabled = getattr(request.app.state, 'checkpointer', None) is not None
    runtime = build_registry(enable_writes=enabled)
    catalog = build_registry(enable_writes=True, catalog=True)
    result = []
    for tool in catalog.all_tools():
        if tool.internal:
            continue
        actual = runtime.get(tool.name)
        available = bool(actual and actual.enabled)
        reason = ''
        if not available:
            if tool.resource_scope == 'platform' and not settings.image_build_enabled:
                reason = '镜像构建功能未启用'
            elif tool.resource_scope == 'knowledge':
                reason = '知识库或报告功能未启用，或配置不完整'
            elif tool.risk_level == 'write' and not enabled:
                reason = '检查点配置缺失' if status == 'disabled' else '检查点连接或迁移状态尚未就绪'
            else:
                reason = '功能未启用'
        result.append({'name': tool.name, 'description': tool.description,
                       'allowed_roles': sorted(tool.allowed_roles), 'resource_scope': tool.resource_scope,
                       'risk_level': tool.risk_level, 'enabled': available, 'reason': reason,
                       'checkpoint_status': status, 'state_scope': 'process'})
    return result
