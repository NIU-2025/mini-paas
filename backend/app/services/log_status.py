from datetime import timedelta
from collections import Counter
import sqlalchemy as sa
from app.models.system_logs import Alert, Probe, Rule, Evaluation, now
from .system_alerts import RULES, condition
from .system_logs import settings
from .log_business import public


def service(db):
    record = db.scalar(sa.select(Evaluation).order_by(Evaluation.created_at.desc()).limit(1))
    result = dict(
        task='mini-paas-alerts', enabled=settings.system_alerts_enabled, period_seconds=60, state='never'
    )
    if record:
        results = record.results or {}
        state = record.state
        if now() - record.created_at > timedelta(minutes=3):
            state = 'interrupted' if not record.finished_at else 'stale'
        result.update(public(record))
        result.update(state=state, counts=dict(Counter(results.values())))
    return result


def cluster():
    from kubernetes import client
    from app.services.instance_service import make_instance_clients

    try:
        make_instance_clients()
        api = client.BatchV1Api()
        cron = api.read_namespaced_cron_job('mini-paas-alerts', 'niu-service', _request_timeout=3)
    except Exception as exc:
        return dict(
            deployment='absent'
            if isinstance(exc, client.ApiException) and exc.status == 404
            else 'unconfirmed'
        )
    result = dict(
        deployment='suspended' if cron.spec.suspend else 'deployed',
        schedule=cron.spec.schedule,
        last_schedule=cron.status.last_schedule_time,
    )
    try:
        jobs = api.list_namespaced_job('niu-service', _request_timeout=3).items
        latest = max(
            (j for j in jobs if any(o.uid == cron.metadata.uid for o in j.metadata.owner_references or [])),
            key=lambda j: j.metadata.creation_timestamp,
            default=None,
        )
        if latest:
            result.update(
                job=latest.metadata.name,
                job_state=next(
                    (
                        c.type
                        for c in latest.status.conditions or []
                        if c.status == 'True' and c.type in ('Failed', 'Complete')
                    ),
                    'running' if latest.status.active else 'unconfirmed',
                ),
            )
    except Exception:
        result['job_state'] = 'unconfirmed'
    return result


def state(rule, probe=None, active=False):
    if not rule or not rule.enabled or not settings.system_alerts_enabled:
        return 'disabled'
    if rule.evaluation_state in ('pending', 'timeout'):
        return rule.evaluation_state
    if not rule.evaluated_at:
        return 'never'
    if now() - rule.evaluated_at > timedelta(minutes=3):
        return 'stale'
    if rule.evaluation_state != 'checked':
        return rule.evaluation_state
    if probe is None:
        return 'checked'
    if probe.state == 'abnormal':
        return 'firing' if active else 'waiting'
    if probe.state == 'healthy' and active:
        return 'recovering'
    return probe.state


def rule_list(db):
    active = set(db.scalars(sa.select(Alert.active_key).where(Alert.active_key.is_not(None))))
    rules = {r.id: r for r in db.scalars(sa.select(Rule).order_by(Rule.id))}
    checks = {k: [] for k in rules}
    for p in db.scalars(sa.select(Probe).order_by(Probe.checked_at.desc())):
        if p.rule_id not in rules:
            continue
        item = public(p)
        item.update(state=state(rules[p.rule_id], p, p.id in active), active=p.id in active)
        checks[p.rule_id].append(item)
    items = []
    for k, r in rules.items():
        item = public(r)
        distribution = Counter(c['state'] for c in checks[k])
        result = state(r)
        if result == 'checked':
            result = 'mixed' if len(distribution) > 1 else next(iter(distribution), 'no_samples')
        item.update(
            name=RULES[k][0] if k in RULES else r.name,
            checks=checks[k],
            distribution=dict(distribution),
            evaluation_state=result,
            condition=condition(k, item),
        )
        items.append(item)
    return dict(service=service(db), items=items)


def decorate(item):
    k = item['rule_id']
    snapshot = item.get('rule_snapshot')
    item.update(
        name=RULES[k][0] if k in RULES else k,
        condition=condition(k, snapshot) if snapshot else '历史条件未采集',
        display=(item.get('trigger_details') or {}).get('display') or item['scope_key'],
        duration_seconds=max(0, int(((item['recovered_at'] or now()) - item['created_at']).total_seconds())),
    )
    return item
