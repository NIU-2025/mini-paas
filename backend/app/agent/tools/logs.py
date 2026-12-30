import re
from datetime import timedelta, datetime
from pydantic import BaseModel, ConfigDict, Field, create_model
from sqlalchemy import select, func
from app.models.agent import AgentRun
from app.models.system_logs import Event, Incident, Alert, now
from app.services.system_logs import diagnosis
from .registry import Tool

NAMES = (
    'search_system_logs',
    'get_log_event_detail',
    'get_error_statistics',
    'get_error_group_detail',
    'get_correlated_events',
    'diagnose_agent_run',
)
TRIGGER = re.compile(
    r'只读诊断|日志中心|系统日志|异常组|错误统计|关联事件|运行诊断|诊断运行|助手失败|运行失败|告警|最近失败|数据库超时|实例.*(?:失败原因|为何.*失败)|Agent.*失败|分析\s*run\b|run_id|event_id|incident_id',
    re.I,
)


class Lookup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hours: int = Field(24, ge=1, le=744)
    limit: int = Field(10, ge=1, le=20)
    time_from: datetime | None = None
    time_to: datetime | None = None
    resource_id: str | None = Field(None, max_length=128)
    status: str | None = Field(None, max_length=24)
    alerts_only: bool = False
    job_uid: str | None = Field(None, max_length=128)
    module: str | None = Field(None, max_length=48)
    error_code: str | None = Field(None, max_length=128)
    level: str | None = Field(None, max_length=12)
    user_id: int | None = Field(None, gt=0)
    run_id: str | None = Field(None, max_length=64)
    event_id: str | None = Field(None, max_length=64)
    incident_id: str | None = Field(None, max_length=64)
    fingerprint: str | None = Field(None, max_length=64)
    operation_id: str | None = Field(None, max_length=64)
    correlation_id: str | None = Field(None, max_length=64)
    http_request_id: str | None = Field(None, max_length=64)


def lookup(name, db, user, args):
    if user.status != 'active' or not any(r.role_code == 'admin' for r in user.roles):
        raise PermissionError
    from app.api.system_logs import Filters, conditions, dto, detail

    args = Lookup.model_validate(args.model_dump())
    params = args.model_dump(
        exclude_none=True, exclude={'limit', 'event_id', 'user_id', 'status', 'alerts_only'}
    )
    f = Filters(**params, actor_user_id=args.user_id)
    if name == 'search_system_logs' and args.alerts_only:
        q = select(Alert).where(Alert.status == (args.status or 'firing')).order_by(Alert.created_at.desc())
        return [dto(a) for a in db.scalars(q.limit(args.limit))]
    if name == 'diagnose_agent_run':
        if args.run_id:
            run = db.get(AgentRun, args.run_id)
            if not run:
                raise LookupError
            return diagnosis(db, run)
        q = select(AgentRun).where(
            AgentRun.created_at >= now() - timedelta(hours=args.hours),
            AgentRun.status.in_(['failed', 'interrupted', 'succeeded', 'partial']),
        )
        if args.status:
            q = q.where(AgentRun.status == args.status)
        if args.user_id:
            q = q.where(AgentRun.user_id == args.user_id)
        return [
            {'run_id': r.id, 'user_id': r.user_id, 'status': r.status, 'health': r.health_status}
            for r in db.scalars(q.order_by(AgentRun.created_at.desc()).limit(args.limit))
        ]
    if name == 'get_log_event_detail':
        row = db.get(Event, args.event_id) if args.event_id else None
        if not row:
            raise LookupError
        return detail(row.id, db)
    if name == 'get_error_group_detail':
        if not (args.incident_id or args.fingerprint):
            raise LookupError
        term = (
            Incident.id == args.incident_id if args.incident_id else Incident.fingerprint == args.fingerprint
        )
        query = select(Incident).where(term)
        if not args.incident_id:
            query = query.where(Incident.last_at >= now() - timedelta(hours=args.hours))
        groups = db.scalars(query.order_by(Incident.last_at.desc()).limit(args.limit)).all()
        evidence = db.execute(
            select(Event.incident_id, Event.id)
            .where(Event.incident_id.in_([i.id for i in groups]))
            .order_by(Event.occurred_at.desc())
            .limit(50)
        ).all()
        return [dict(**dto(i), event_ids=[eid for gid, eid in evidence if gid == i.id][:4]) for i in groups]
    terms = conditions(f, name == 'get_correlated_events')
    terms += [Event.stage_code != 'log_query']
    if db.info.get('agent_run_id'):
        terms.append(Event.run_id.is_distinct_from(db.info['agent_run_id']))
    if name == 'get_error_statistics':
        q = (
            select(Event.error_code, func.count(), func.count(func.distinct(Event.actor_user_id)))
            .where(*terms, Event.level.in_(['ERROR', 'CRITICAL']))
            .group_by(Event.error_code)
            .order_by(func.count().desc())
        )
        items = [dict(code=k, count=n, users=u) for k, n, u in db.execute(q.limit(args.limit + 1))]
    else:
        order = Event.occurred_at.asc() if name == 'get_correlated_events' else Event.occurred_at.desc()
        items = [
            {
                k: getattr(e, k)
                for k in (
                    'id',
                    'module',
                    'stage_code',
                    'outcome',
                    'error_code',
                    'occurred_at',
                    'run_id',
                    'actor_user_id',
                )
            }
            for e in db.scalars(select(Event).where(*terms).order_by(order, Event.id).limit(args.limit + 1))
        ]
    return dict(
        time_from=f.time_from,
        time_to=f.time_to,
        items=items[: args.limit],
        truncated=len(items) > args.limit,
        coverage='partial' if items else 'unknown',
        hours=args.hours,
    )


FIELDS = {
    'search_system_logs': 'hours limit time_from time_to resource_id level module error_code user_id run_id operation_id alerts_only status',
    'get_log_event_detail': 'event_id',
    'get_error_statistics': 'hours limit time_from time_to module error_code',
    'get_error_group_detail': 'incident_id fingerprint hours limit',
    'get_correlated_events': 'hours limit time_from time_to run_id operation_id job_uid correlation_id http_request_id',
    'diagnose_agent_run': 'hours limit user_id run_id status',
}
SCHEMAS = {
    name: create_model(
        name + '_input',
        __config__=ConfigDict(extra='forbid'),
        **{k: (Lookup.model_fields[k].annotation, Lookup.model_fields[k]) for k in keys.split()},
    )
    for name, keys in FIELDS.items()
}


def register(registry):
    for name, label in zip(
        NAMES,
        (
            '检索系统事件；查未恢复告警用 alerts_only=true,status=firing',
            '按 event_id 查事件',
            '按错误码统计',
            '按 incident_id 或 fingerprint 查异常组',
            '按精确关联 ID 查事件',
            '按 run_id 诊断运行或查最近运行',
        ),
    ):
        registry.register(
            Tool(
                name,
                label,
                SCHEMAS[name],
                lambda db, user, args, n=name: lookup(n, db, user, args),
                frozenset({'admin'}),
                resource_scope='cluster',
            )
        )
