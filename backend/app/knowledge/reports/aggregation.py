from datetime import timedelta
from sqlalchemy import select

from app.models.agent import OperationAudit as Audit
from app.models.knowledge import DailySnapshot
from .collectors import activity, interval, audit_scope
from .periods import MONTH, local, utc


def aggregate(rows, days):
    usable = [r for r in rows if r['count']]
    if not usable:
        return None
    duration = sum(r['step'] * r['count'] for r in usable)
    return dict(avg=sum(r['sum'] * r['step'] for r in usable)/duration,
                peak=max(r['max'] for r in usable), unit=usable[0]['unit'],
                coverage=min(1, duration/(86400*days)),
                quality='available' if len(usable)==days and all(r['status']=='available' for r in usable) else 'partial')


def build(db, task):
    start, end = task.period_start, task.period_end
    days = (end-start).days
    period = [str(local(start)), str(local(end))]
    scope = 'workspace' if task.scope_id else 'cluster'
    query = select(DailySnapshot).where(DailySnapshot.scope_type == task.scope_type,
        DailySnapshot.scope_id == task.scope_id, DailySnapshot.schema_version == 1).order_by(DailySnapshot.snapshot_date)
    snaps = db.scalars(query.where(DailySnapshot.period_start >= start, DailySnapshot.period_end <= end)).all()
    usable = [s for s in snaps if s.status in ('available','partial')]
    facts, instances, trend = {}, {}, []
    def add(key, value, unit, source, quality='available', coverage=None):
        if value is not None:
            facts[key] = dict(value=round(value, 5), unit=unit, source=source, quality=quality,
                              coverage=coverage, period=period)
    for key, (value, unit, source) in activity(db, task.scope_id, start, end).items():
        add(key, value, unit, source)
    for s in usable:
        for key, name in s.metrics_data['instances'].items():
            instances[key] = {'name': name, 'operations': {}}
        if task.report_type == MONTH:
            trend.append({'day': str(s.snapshot_date), **{k: round(v['sum']/v['count'], 3)
                for k,v in s.metrics_data['metrics'].items() if k in ('cpu','memory','disk') and v['count']}})
    if task.scope_id:
        for key, name, action, status in db.execute(select(Audit.resource_id, Audit.resource_name, Audit.action_type,
                Audit.execution_status).where(audit_scope(task.scope_id), interval(Audit.finished_at, start, end),
                                               Audit.resource_id.is_not(None))):
            ops = instances.setdefault(str(key), {'name': name, 'operations': {}})['operations']
            label = f'{action}.{status}'
            ops[label] = ops.get(label, 0)+1
    keys = set().union(*(s.metrics_data['metrics'] for s in usable))
    def roll(group, key, size):
        return aggregate([s.metrics_data['metrics'][key] for s in group if key in s.metrics_data['metrics']], size)
    prev = []
    if task.report_type == MONTH:
        before = utc((local(start) - timedelta(days=1)).replace(day=1))
        prev = db.scalars(query.where(DailySnapshot.period_start >= before, DailySnapshot.period_end <= start)).all()
    for key in sorted(keys):
        result = roll(usable, key, days)
        if result:
            for agg in ('avg','peak'):
                add(f'{scope}.{key}.{agg}', result[agg], result['unit'], 'Prometheus', result['quality'], result['coverage'])
            if prev and result['quality']=='available':
                previous = roll(prev, key, (start-before).days)
                if previous and previous['quality']=='available' and previous['unit']==result['unit']:
                    add(f'{scope}.{key}.avg_change', result['avg']-previous['avg'], result['unit'], '与上月均值之差')
    if usable and usable[-1].period_end == end:
        last = usable[-1]
        for key, value in last.metrics_data['point'].items():
            if key == 'restarts.increase':
                continue
            unit = next((unit for name,unit in [('cpu','m'),('memory','MiB'),('storage','GiB')] if name in key), '个')
            add(f'{scope}.{key}', value, unit, '采集时点 '+last.collected_at.isoformat()+'Z')
    increments = [s.metrics_data['point'].get('restarts.increase') for s in usable]
    increments = [v for v in increments if v is not None]
    if increments:
        add(f'{scope}.restarts', sum(increments), '次', 'Prometheus increase 估算',
            'available' if len(increments)==days else 'partial', len(increments)/days)
    quality = 'available' if len(usable)==days and all(s.status=='available' for s in usable) else (
        'partial' if usable else 'no_data')
    if not task.scope_id:
        for name in ('cpu','memory','storage'):
            allocated = facts.get('cluster.quota.'+name+'.allocated')
            limit = facts.get('cluster.quota.'+name+'.total')
            if allocated and limit and limit['value']:
                add('cluster.'+name+'.quota_reserved_pct', 100*allocated['value']/limit['value'],
                    '%', '采集时点配额预留比例，分母为平台用户总配额')
    return dict(period=period, report_type=task.report_type, facts=facts, instances=instances, trend=trend,
                quality={'status': quality, 'days': days, 'covered': len(usable), 'missing_metrics':
                sorted(set().union(*(s.data_quality.get('missing', []) for s in snaps)))}, schema_version=1)
