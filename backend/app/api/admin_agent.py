from datetime import datetime, timedelta, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from app.services.monitoring.log_sanitizer import redact
from sqlalchemy.orm import Session
from app.api.auth_dependencies import require_admin
from app.agent.tools.platform import build_registry
from app.agent import monitoring
from app.core.config import settings
from app.db.dependencies import get_db
from app.models import User
from app.models.agent import AgentRun, AgentToolExecution, OperationAudit
from app.services.operation_service import operation_info

router = APIRouter(prefix='/admin/agent')


@router.get('/operation-audits')
def operation_audits(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                     user_id: int | None = Query(None, gt=0), action: str | None = Query(None, max_length=48),
                     status: str | None = Query(None, max_length=24),
                     source: str | None = Query(None, max_length=16),
                     resource_type: str | None = Query(None, max_length=32),
                     namespace: str | None = Query(None, max_length=128),
                     resource_name: str | None = Query(None, max_length=253),
                     approval_status: str | None = Query(None, max_length=20),
                     operation_id: str | None = Query(None, max_length=36),
                     days: int | None = Query(None,ge=1,le=90),
                     admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    conditions = []
    if user_id is not None:
        conditions.append(OperationAudit.actor_user_id == user_id)
    if action:
        conditions.append(OperationAudit.action_type == action)
    if status:
        conditions.append(OperationAudit.execution_status == status)
    if source:
        conditions.append(OperationAudit.source == source)
    if resource_type:
        conditions.append(OperationAudit.resource_type == resource_type)
    if namespace:
        conditions.append(OperationAudit.namespace_snapshot == namespace)
    for value,column in ((resource_name,OperationAudit.resource_name),(approval_status,OperationAudit.approval_status),
                         (operation_id,OperationAudit.operation_id)):
        if value:
            conditions.append(column==value)
    if days:
        conditions.append(OperationAudit.created_at>=_period(days))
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
    from app.services.platform_operations import refresh_observation
    refresh_observation(db, operation)
    calls = db.execute(select(AgentToolExecution.id,AgentToolExecution.tool_name,AgentToolExecution.execution_status)
                       .where(AgentToolExecution.operation_id==operation_id)).mappings().all()
    return {**operation_info(operation), 'calls':[dict(call) for call in calls], 'actor_user_id': operation.actor_user_id,
            'actor_name': operation.actor_name_snapshot}


def _period(days):
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)


@router.get('/metrics')
def metrics(days: int = Query(7, ge=1, le=90), scope: Literal['period', 'all'] = 'period',
            until: datetime | None = None, user_id: int | None = Query(None, gt=0),
            admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return monitoring.metrics(db, user_id, days, scope, until)


@router.get('/runs')
def runs(page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
         days: int = Query(7, ge=1, le=90), scope: Literal['period', 'all'] = 'period',
         until: datetime | None = None, user_id: int | None = Query(None, gt=0),
         admin: User = Depends(require_admin), db: Session = Depends(get_db), health: str | None = None, status: str | None = None):
    return monitoring.run_page(db, page, page_size, owner_id=user_id, days=days, scope=scope, until=until, admin=True, health=health, status=status)


def _admin_run(run_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    run = db.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    return run


@router.get('/runs/{run_id}')
def run_detail(run=Depends(_admin_run), db: Session = Depends(get_db)):
    return monitoring.run_info(run, monitoring.usage(db, [], runs=[run])[run.id])


@router.get('/runs/{run_id}/diagnosis')
def run_diagnosis(run=Depends(_admin_run), db: Session = Depends(get_db)):
    from app.services.system_logs import diagnosis
    return diagnosis(db,run)


@router.get('/runs/{run_id}/steps')
@router.get('/runs/{run_id}/model-calls')
def run_steps(request: Request, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
              run=Depends(_admin_run), db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return monitoring.local_detail(db, run, page, page_size, request.url.path.endswith('/model-calls'), viewer=admin)


def _trace_target(run=Depends(_admin_run), db: Session = Depends(get_db)):
    return monitoring.trace_target(db, run)


@router.get('/runs/{run_id}/trace')
async def run_trace(ids=Depends(_trace_target), cursor: str | None = Query(None, max_length=512)):
    return await monitoring.fetch_trace(ids, cursor)


def _filters(scope, days, user_id, tool_name, status, authorization_status, operation_id,
             run_id, tool_call_id, time_basis, until):
    if time_basis == 'run':
        where, _ = monitoring.window(user_id, days, scope, until)
        conditions = [select(AgentRun.id).where(*where, AgentRun.id == AgentToolExecution.run_id,
                      AgentRun.user_id == AgentToolExecution.user_id).exists()]
    else:
        conditions = [] if scope == 'all' else [AgentToolExecution.created_at >= _period(days)]
    for value, column in ((run_id, AgentToolExecution.run_id), (tool_call_id, AgentToolExecution.tool_call_id),
                          (user_id, AgentToolExecution.user_id), (tool_name, AgentToolExecution.tool_name),
                          (status, AgentToolExecution.execution_status), (operation_id, AgentToolExecution.operation_id),
                          (authorization_status, AgentToolExecution.authorization_status)):
        if value is not None and value != '':
            conditions.append(column == value)
    return conditions


def _arguments(row):
    from app.schemas.platform_action import WRITES
    if not isinstance(row.arguments,dict):
        return {}
    if row.tool_name in WRITES:
        try:
            return WRITES[row.tool_name][1].model_validate(row.arguments).model_dump(exclude_none=True)
        except ValueError:
            return {}
    import re
    keys = {'instance_id','user_id','tail_lines','limit','namespace','kind','name','uid','container',
            'pod_name','source','hours','page','previous','operation_id'}
    if row.tool_name=='plan_instance_operations':
        return {'actions':[a for a in (row.arguments.get('actions') or [])[:5] if a in ('create','start','stop','restart','delete')]}
    return {k:v for k,v in row.arguments.items() if k in keys and (type(v) in (int,bool) or
        isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,253}',v) and not v.startswith('sk-'))}


@router.get('/tool-executions')
def tool_executions(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                    user_id: int | None = Query(None, gt=0), tool_name: str | None = Query(None, max_length=100),
                    status: str | None = Query(None, max_length=20), days: int = Query(7, ge=1, le=90),
                    scope: Literal['period', 'all'] = Query('period'),
                    run_id: str | None = Query(None, max_length=36), tool_call_id: str | None = Query(None, max_length=64),
                    time_basis: Literal['run', 'attempt'] = 'attempt', until: datetime | None = None,
                    authorization_status: str | None = Query(None, max_length=20),
                    operation_id: str | None = Query(None, max_length=36),
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    conditions = _filters(scope, days, user_id, tool_name, status, authorization_status, operation_id,
                          run_id, tool_call_id, time_basis, until)
    query = select(AgentToolExecution).where(*conditions)
    total = db.scalar(select(func.count()).select_from(AgentToolExecution).where(*conditions)) or 0
    rows = db.scalars(query.order_by(AgentToolExecution.created_at.desc(), AgentToolExecution.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    usernames = dict(db.execute(select(User.id,User.username).where(User.id.in_({r.user_id for r in rows}))).all()) if rows else {}
    return {'items': [{'id': row.id, 'run_id': row.run_id, 'user_id': row.user_id, 'tool_name': row.tool_name, 'username': usernames.get(row.user_id),
        'tool_call_id': row.tool_call_id, 'arguments': _arguments(row), 'authorization_status': row.authorization_status,
        'operation_id': row.operation_id, 'risk_level': row.risk_level,
        'execution_status': row.execution_status, 'result_summary': redact(row.result_summary, 300) if row.result_summary else None,
        'error_code': row.error_code, 'duration_ms': row.duration_ms, 'created_at': row.created_at} for row in rows],
        'page': page, 'page_size': page_size, 'total': total}


@router.get('/tool-statistics')
def tool_statistics(days: int = Query(7, ge=1, le=90), scope: Literal['period', 'all'] = Query('period'),
                    user_id: int | None = Query(None, gt=0), tool_name: str | None = Query(None, max_length=100),
                    status: str | None = Query(None, max_length=20),
                    run_id: str | None = Query(None, max_length=36), tool_call_id: str | None = Query(None, max_length=64),
                    time_basis: Literal['run', 'attempt'] = 'attempt', until: datetime | None = None,
                    authorization_status: str | None = Query(None, max_length=20),
                    operation_id: str | None = Query(None, max_length=36),
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Aggregate retained audit rows; counts are attempts, not business completions."""
    conditions = _filters(scope, days, user_id, tool_name, status, authorization_status, operation_id,
                          run_id, tool_call_id, time_basis, until)
    query = (select(AgentToolExecution.tool_name, AgentToolExecution.execution_status,
                    AgentToolExecution.authorization_status, func.count(AgentToolExecution.id),
                    func.max(AgentToolExecution.created_at)).where(*conditions)
             .group_by(AgentToolExecution.tool_name, AgentToolExecution.execution_status,
                       AgentToolExecution.authorization_status))
    grouped = {}
    for name, execution, authorization, count, last in db.execute(query).all():
        item = grouped.setdefault(name, {'tool_name': name, 'calls': 0, 'denied': 0,
            'succeeded': 0, 'failed': 0, 'pending': 0, 'cancelled': 0, 'other': 0, 'last_called_at': None})
        item['calls'] += count
        if authorization == 'denied': item['denied'] += count
        if execution in ('succeeded', 'success'): bucket = 'succeeded'
        elif execution in ('failed', 'timed_out', 'denied', 'error', 'blocked', 'timeout'): bucket = 'failed'
        elif execution in ('started', 'pending', 'awaiting_approval', 'executing', 'accepted', 'running','waiting_external','approved','preparing'): bucket = 'pending'
        elif execution in ('cancelled', 'rejected', 'expired'): bucket = 'cancelled'
        else: bucket = 'other'
        item[bucket] += count
        if last and (item['last_called_at'] is None or last > item['last_called_at']): item['last_called_at'] = last
    items = sorted(grouped.values(), key=lambda item: (-item['calls'], item['tool_name']))
    totals = {key: sum(item[key] for item in items) for key in ('calls', 'denied', 'succeeded', 'failed', 'pending', 'cancelled', 'other')}
    return {'range': {'scope': scope, 'days': days if scope == 'period' else None},
            'as_of': datetime.now(timezone.utc), 'totals': totals, 'items': items}


@router.get('/tools')
def tools(request: Request, admin: User = Depends(require_admin)):
    status = getattr(request.app.state, 'checkpoint_status', 'disabled')
    enabled = getattr(request.app.state, 'checkpointer', None) is not None
    runtime = build_registry(enable_writes=enabled)
    catalog = build_registry(enable_writes=True, catalog=True)
    result = []
    for tool in catalog.all_tools():
        actual = runtime.get(tool.name)
        available = bool(actual and actual.enabled)
        reason = ''
        if not available:
            if tool.name in ('list_image_build_capabilities', 'get_image_build_status', 'get_image_build_logs', 'prepare_image_build') and not settings.image_build_enabled:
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
                       'internal': tool.internal, 'requires_approval': tool.requires_approval,
                       'input_schema': (tool.admin_input_schema or tool.input_schema).model_json_schema(),
                       'dependencies': (['checkpoint'] if tool.requires_approval else []) +
                           (['image_build'] if tool.resource_scope=='platform' else []) +
                           (['knowledge'] if tool.resource_scope=='knowledge' else []),
                       'checkpoint_status': status, 'state_scope': 'process'})
    return result
