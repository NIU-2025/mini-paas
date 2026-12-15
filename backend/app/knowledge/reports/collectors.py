"""Read only fixed catalogue queries. Store aggregates, never sample bodies or event text."""
from datetime import timezone, timedelta
from math import ceil

from sqlalchemy import select, func, or_, distinct

from app.core.config import settings
from app.models import User, Instance, UserResourceQuota, ImageBuildTask, InstanceResourceAllocation
from app.models.agent import AgentRun, AgentToolExecution, OperationAudit as Audit
from app.models.knowledge import DailySnapshot, utcnow
from app.services.monitoring import prometheus_provider as prom, promql_catalog as catalog
from .periods import local


def interval(column, start, end):
    return (column >= start) & (column < end)


def samples(metric, unit, expression, scope, start, end):
    step = max(settings.knowledge_report_step_seconds, ceil(86400/settings.prometheus_max_points))
    begin, stop = [int(t.replace(tzinfo=timezone.utc).timestamp()) for t in (start, end)]
    expected = ceil((stop-begin)/step)
    try:
        points, warned = prom._range(expression, begin, stop-1, step)
        values = [v for t, v in points.items() if v is not None and begin <= t < stop]
        status = 'no_data' if not values else 'partial' if warned or len(values) < expected else 'available'
    except Exception:
        values, status = [], 'unavailable'
    return dict(metric_id=metric, unit=unit, entity=scope, source='Prometheus', aggregation='sample',
                period_start=start.isoformat(), period_end=end.isoformat(), collected_at=utcnow().isoformat(),
                step=step, expected=expected, count=len(values), sum=sum(values) if values else None,
                min=min(values, default=None), max=max(values, default=None), coverage=len(values)/expected,
                status=status, schema_version=1, reason=None if status == 'available' else status)


def audit_scope(uid):
    if uid:
        return (Audit.resource_type == 'instance') & (Audit.target_user_id == uid) & (Audit.actor_user_id == uid)
    return Audit.id.is_not(None)


def activity(db, uid, start, end):
    first = db.scalar(select(func.min(User.created_at)).where(User.id==uid if uid else True))
    if first is None or first >= end:
        return {}
    operations = db.execute(select(Audit.action_type, Audit.execution_status, func.count())
        .where(audit_scope(uid), interval(Audit.finished_at, start, end))
        .group_by(Audit.action_type, Audit.execution_status))
    facts = {f'operations.{action}.{status}': (n, '次', 'operation_audits.finished_at')
             for action, status, n in operations}
    for status in ('accepted', 'blocked', 'succeeded', 'failed'):
        facts['audit.' + status] = (sum(v[0] for key, v in facts.items()
            if key.startswith('operations.') and key.endswith('.'+status)), '次', 'operation_audits.finished_at')
    resources = select(func.count()).select_from(Audit).where(audit_scope(uid),
        Audit.resource_type=='instance', interval(Audit.finished_at,start,end))
    for action in ('create','delete','start','stop','restart'):
        facts['instances.'+action] = (db.scalar(resources.where(Audit.action_type==action,
            Audit.execution_status=='succeeded')), '次', '成功终态操作')
    if uid:
        return facts
    def count(column, *where):
        return db.scalar(select(func.count()).select_from(column.class_).where(interval(column, start, end), *where))
    facts['users.active'] = (db.scalar(select(func.count(distinct(Audit.actor_user_id))).where(
        interval(Audit.created_at, start, end))), '人', '提交操作的独立账号')
    facts['users.created'] = (count(User.created_at), '人', 'users.created_at')
    facts['instances.new_retained'] = (count(Instance.created_at), '个', '周期创建且采集时仍保留的记录')
    facts['build.submitted'] = (count(ImageBuildTask.created_at), '次', 'image_build_tasks.created_at')
    for label, cls, status in [('build', ImageBuildTask, ImageBuildTask.status), ('agent', AgentRun, AgentRun.status),
                               ('tools', AgentToolExecution, AgentToolExecution.execution_status)]:
        for value, n in db.execute(select(status, func.count()).where(interval(cls.finished_at, start, end)).group_by(status)):
            facts[f'{label}.{value}'] = (n, '次', cls.__tablename__+'.finished_at')
    durations = [(b-a).total_seconds() for a, b in db.execute(select(ImageBuildTask.started_at, ImageBuildTask.finished_at)
                 .where(interval(ImageBuildTask.finished_at, start, end), ImageBuildTask.started_at.is_not(None))) if b >= a]
    if durations:
        facts['build.duration.avg'] = (sum(durations)/len(durations), 's', '已完成构建')
    tokens = [u['total_tokens'] for u in db.scalars(select(AgentRun.token_usage)
              .where(interval(AgentRun.finished_at, start, end))) if u and isinstance(u.get('total_tokens'), int)]
    if tokens:
        facts['agent.tokens'] = (sum(tokens), 'Token', '有用量记录的会话')
    return facts


def eligible(db, start, end):
    ids = select(Instance.user_id).where(Instance.created_at < end)
    audit = select(Audit.target_user_id).where(Audit.resource_type == 'instance', Audit.actor_user_id == Audit.target_user_id,
        or_(interval(Audit.created_at, start, end), interval(Audit.finished_at, start, end)))
    snap = select(DailySnapshot.scope_id).where(DailySnapshot.scope_type == 'user',
        DailySnapshot.period_start >= start, DailySnapshot.period_end <= end)
    return select(User.id).where(User.status == 'active', User.created_at < end,
                                 User.id.in_(ids.union(audit, snap))).order_by(User.id)


def point_snapshot(db, uid, rows):
    point = {'instances.stock': len(rows), 'instances.desired_running': sum(i.desired_state == 'running' for i in rows)}
    query = select(UserResourceQuota)
    if uid:
        query = query.where(UserResourceQuota.user_id == uid)
    quotas = db.scalars(query).all()
    for key, unit in [('cpu','millicores'), ('memory','mib'), ('storage','gib')]:
        if quotas:
            total = sum(getattr(q, f'{key}_quota_{unit}') for q in quotas)
            used = sum(getattr(q, f'{key}_allocated_{unit}') for q in quotas)
            for kind, value in [('total', total), ('allocated', used), ('remaining', total-used)]:
                point[f'quota.{key}.{kind}'] = value
        column = getattr(InstanceResourceAllocation, key + '_' + unit)
        allocated = select(func.sum(column))
        if uid:
            allocated = allocated.where(InstanceResourceAllocation.user_id == uid)
        point['reserved.'+key] = db.scalar(allocated) or 0
    if not uid:
        point['users.stock'] = db.scalar(select(func.count(User.id)))
        try:
            from app.services.monitoring.kubernetes_provider import clients, component_name
            core, _ = clients()
            nodes = core.list_node(_request_timeout=6).items
            pods = core.list_pod_for_all_namespaces(_request_timeout=6).items
            point['nodes.total'] = len(nodes)
            point['nodes.ready'] = sum(any(c.type == 'Ready' and c.status == 'True'
                                           for c in n.status.conditions or []) for n in nodes)
            point['pods.total'] = len(pods)
            point['pods.abnormal'] = sum(p.status.phase in ('Pending','Unknown','Failed') for p in pods)
            system = [p for p in pods if p.metadata.namespace == 'kube-system' and component_name(p)]
            point['components.pods'] = len(system)
            point['components.not_ready'] = sum(not any(c.type == 'Ready' and c.status == 'True'
                for c in p.status.conditions or []) for p in system)
        except Exception:
            point['nodes.ready'] = None
    return point


def collect(db, task):
    uid, start, end = task.scope_id, task.period_start, task.period_end
    current = end <= utcnow() <= end + timedelta(hours=2)
    rows = db.scalars(select(Instance).where(Instance.created_at < (utcnow() if current else end),
                 Instance.user_id == uid if uid else True)).all()
    point = point_snapshot(db, uid, rows) if current else {}
    names = {str(i.id): i.name for i in rows if i.created_at < end}
    metrics = {}
    if uid:
        user = db.get(User, uid)
        for instance_id, name in db.execute(select(Audit.resource_id, Audit.resource_name)
                .where(audit_scope(uid), Audit.resource_id.is_not(None),
                       Audit.namespace_snapshot == user.namespace_name, interval(Audit.finished_at, start, end))):
            if not db.scalar(select(Instance.id).where(Instance.id==instance_id, Instance.user_id!=uid)):
                names.setdefault(str(instance_id), name)
        deployments = [i.deployment_name for i in rows if i.created_at < end and i.deployment_name == f'mp-{i.id}']
        deployments += [f'mp-{key}' for key in names if key.isdecimal() and f'mp-{key}' not in deployments]
        queries = catalog.workload_queries(user.namespace_name, deployments=deployments) if deployments else {}
    else:
        queries = catalog.node_queries()
        queries['not_ready'] = ('节点', 'sum(kube_node_status_condition{condition="Ready",status!="true",job="kube-state-metrics"})')
        queries['restarts'] = ('次', 'sum(kube_pod_container_status_restarts_total{job="kube-state-metrics"})')
    if 'restarts' in queries:
        counter = queries.pop('restarts')[1][4:-1]
        queries['restart_rate'] = ('次/s', 'sum(rate(' + counter + '[5m]))')
        queries['restart_delta'] = ('次', 'sum(increase(' + counter + '[24h]))')
    db.rollback()
    for key, (unit, expression) in queries.items():
        if key == 'restart_delta':
            try:
                result, warned, _ = prom._get('query', query=expression, time=int(end.replace(tzinfo=timezone.utc).timestamp())-1)
                if result['result'] and not warned:
                    point['restarts.increase'] = prom.number(result['result'][0]['value'][1])
            except Exception:
                pass
            continue
        metrics[key] = samples(key, unit, expression, uid, start, end)
    available = [v for v in metrics.values() if v['count']]
    status = ('available' if available and all(v['status']=='available' for v in metrics.values()) and current
              and (uid or point.get('nodes.ready') is not None) else 'partial' if available or point else 'no_data')
    return {'metrics': metrics, 'point': point, 'instances': names if uid else {}}, {
        'status': status, 'observed_at': utcnow().isoformat(), 'historical_backfill': not current,
        'missing': [key for key, value in metrics.items() if value['status'] != 'available']}
