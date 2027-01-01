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
    r'只读诊断|日志中心|系统日志|异常组|错误统计|关联事件|运行诊断|诊断运行|助手失败|运行失败|告警|最近失败|数据库超时|实例.*(?:失败原因|为何.*失败)|Agent.*失败|分析\s*run\b|run_id|event_id|incident_id|alert_id',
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
    alert_id: str | None = Field(None, max_length=64)
    event_id: str | None = Field(None, max_length=64)
    incident_id: str | None = Field(None, max_length=64)
    fingerprint: str | None = Field(None, max_length=64)
    operation_id: str | None = Field(None, max_length=64)
    correlation_id: str | None = Field(None, max_length=64)
    http_request_id: str | None = Field(None, max_length=64)


def brief(rows):
    return [
        {
            k: r.get(k)
            for k in (
                'id',
                'module_label',
                'description',
                'actor_name',
                'resource_name',
                'error_code',
                'occurred_at',
                'run_id',
                'operation_id',
                'outcome',
                'actor_user_id',
            )
        }
        for r in rows
    ]


def _bounded_rows(rows, limit):
    if len(rows)<=limit:
        return rows
    return dict(items=rows[:limit],total=None,truncated=True,returned=limit,has_more=True)


def lookup(name, db, user, args):
    if user.status != 'active' or not any(r.role_code == 'admin' for r in user.roles):
        raise PermissionError
    from app.api.system_logs import (
        Filters,
        conditions,
        dto,
        detail,
        alert_detail,
        incident,
        groups as summarize,
    )
    from app.services.log_business import present
    from app.services.log_status import decorate

    args = Lookup.model_validate(args.model_dump())
    params = args.model_dump(
        exclude_none=True, exclude={'limit', 'event_id', 'user_id', 'status', 'alerts_only'}
    )
    f = Filters(**params, actor_user_id=args.user_id)
    if name == 'search_system_logs' and args.alerts_only:
        q = select(Alert).where(Alert.status == (args.status or 'firing')).order_by(Alert.created_at.desc(),Alert.id.desc())
        return _bounded_rows([decorate(dto(a)) for a in db.scalars(q.limit(args.limit+1))],args.limit)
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
        return _bounded_rows([
            {'run_id': r.id, 'user_id': r.user_id, 'status': r.status, 'health': r.health_status}
            for r in db.scalars(q.order_by(AgentRun.created_at.desc(),AgentRun.id.desc()).limit(args.limit+1))
        ],args.limit)
    if name == 'get_log_event_detail':
        if sum(bool(x) for x in (args.event_id, args.incident_id, args.alert_id)) != 1:
            raise LookupError
        target = {}
        eid = args.event_id
        if args.alert_id:
            target = alert_detail(args.alert_id, db)
            eid = target.get('event_id')
        if args.incident_id:
            group = incident(args.incident_id, db)
            target = {k: v for k, v in group.items() if k not in ('events', 'actions')}
            eid = target.get('last_event_id')
        row = db.get(Event, eid) if eid else None
        if not row:
            if target:
                return dict(target=target, coverage='关联事件已过期或未采集')
            raise LookupError
        result = detail(row.id, db)
        if target:
            result['target'] = target
        links = [
            col == getattr(row, col.key)
            for col in (Event.http_request_id, Event.run_id, Event.operation_id, Event.correlation_id)
            if getattr(row, col.key)
        ]
        if row.resource_type and row.resource_id:
            links.append((Event.resource_type == row.resource_type) & (Event.resource_id == row.resource_id))
        start, end = row.occurred_at - timedelta(hours=1), min(now(), row.occurred_at + timedelta(hours=1))
        window = [Event.occurred_at >= start, Event.occurred_at <= end]
        result.update(
            window_start=start, window_end=end, coverage='关联样本最多 10 条，不能由缺失证据判断健康'
        )
        if links:
            from sqlalchemy import or_

            query = (
                select(Event)
                .where(*window, Event.id != eid, or_(*links))
                .order_by(Event.occurred_at.desc(), Event.id)
                .limit(10)
            )
            result['related'] = brief(present(db, db.scalars(query)))
        terms = [
            Event.module == row.module,
            Event.stage_code == row.stage_code,
            Event.error_code == row.error_code,
            Event.http_status == row.http_status,
        ]
        if (row.attributes or {}).get('route'):
            terms.append(Event.attributes['route'].as_string() == row.attributes['route'])
        result['same_event_count'] = db.scalar(select(func.count()).select_from(Event).where(*window, *terms))
        # Query live database state by stable identifiers only, never by a historical display name.
        from app.models.instance import Instance
        from app.models.knowledge import KnowledgeDocument, KnowledgeVersion
        from app.models.system_logs import Probe
        from app.services.system_logs import digest
        from app.services.log_business import clean

        current = {}
        if row.resource_type in ('instance', 'instances') and str(row.resource_id).isdigit():
            instance = db.get(Instance, int(row.resource_id))
            if instance and (not row.target_user_id or instance.user_id == row.target_user_id):
                current['instance'] = dict(
                    id=instance.id,
                    owner_id=instance.user_id,
                    desired=instance.desired_state,
                    creation=instance.creation_status,
                    operation=instance.operation_status,
                    error=clean(instance.operation_error_code),
                )
        doc = (row.business or {}).get('document_id') or (
            row.resource_id if row.resource_type == 'knowledge_documents' else None
        )
        if doc and str(doc).isdigit():
            document = db.get(KnowledgeDocument, int(doc))
            if document:
                version = (
                    db.get(KnowledgeVersion, document.current_version_id)
                    if document.current_version_id
                    else None
                )
                current['document'] = dict(
                    status=document.status,
                    version=version.version_number if version else None,
                    version_status=version.status if version else None,
                    chunks=version.chunk_count if version else None,
                )
        if row.dependency in ('mysql', 'postgresql', 'langfuse', 'prometheus', 'kubernetes', 'qdrant'):
            probe = db.get(Probe, digest(row.dependency, row.dependency))
            if probe:
                result['last_probe'] = dict(
                    status=probe.state, checked=probe.checked_at, evidence=probe.measurement
                )
        if current:
            result['current_database_state'] = dict(current, checked_at=now())
        if row.run_id:
            run = db.get(AgentRun, row.run_id)
            if run:
                info = diagnosis(db, run)
                result['run'] = {k: info[k] for k in ('health_status', 'safe_summary', 'primary_failure')}
        return result
    if name == 'get_error_group_detail':
        if not (args.incident_id or args.fingerprint):
            raise LookupError
        term = (
            Incident.id == args.incident_id if args.incident_id else Incident.fingerprint == args.fingerprint
        )
        query = select(Incident).where(term)
        if not args.incident_id:
            query = query.where(Incident.last_at >= now() - timedelta(hours=args.hours))
        groups = db.scalars(query.order_by(Incident.last_at.desc(),Incident.id.desc()).limit(args.limit+1)).all()
        evidence = db.execute(
            select(Event.incident_id, Event.id)
            .where(Event.incident_id.in_([i.id for i in groups]))
            .order_by(Event.occurred_at.desc())
            .limit(50)
        ).all()
        summaries = [
            dict(**dto(i), event_ids=[eid for gid, eid in evidence if gid == i.id][:4]) for i in groups
        ]
        summarize(db, summaries)
        return _bounded_rows(summaries,args.limit)
    terms = conditions(f, name == 'get_correlated_events')
    terms += [Event.stage_code != 'log_query']
    if db.info.get('agent_run_id'):
        terms.append(Event.run_id.is_distinct_from(db.info['agent_run_id']))
    if name == 'get_error_statistics':
        q = (
            select(Event.error_code, func.count(), func.count(func.distinct(Event.target_user_id)))
            .where(*terms, Event.level.in_(['ERROR', 'CRITICAL']))
            .group_by(Event.error_code)
            .order_by(func.count().desc())
        )
        items = [dict(code=k, count=n, users=u) for k, n, u in db.execute(q.limit(args.limit + 1))]
    else:
        order = Event.occurred_at.asc() if name == 'get_correlated_events' else Event.occurred_at.desc()
        items = brief(
            present(
                db, db.scalars(select(Event).where(*terms).order_by(order, Event.id).limit(args.limit + 1))
            )
        )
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
    'get_log_event_detail': 'event_id incident_id alert_id',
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
            '按 event_id、incident_id 或 alert_id 之一查事实、同类频率与关联事件',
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
