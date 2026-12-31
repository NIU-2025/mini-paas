from datetime import timedelta, timezone
from app.models import User
from app.models.model_service import PersonalModelVersion
from app.models.system_logs import Evaluation
from .log_business import clean, utc_json
import httpx
import sqlalchemy as sa
from app.core.config import settings as cfg
from app.db.session import SessionLocal
from app.models.system_logs import Rule, Probe, Alert, Notice, Receipt, Event, Incident, now, uid
from app.models.agent import AgentRun, AgentModelCall
from app.models.model_service import AgentModelBinding
from .system_logs import digest, emit_event, safe

RULES = {
    'agent': ('助手运行失败率', 20, 10, 10, 1),
    'llm': ('个人模型连续失败', 1, 60, 1, 5),
    'reranker': ('重排序调用失败率', 30, 15, 10, 1),
    'compensation': ('实例资源补偿失败', 1, 60, 1, 1),
    'jobs': ('后台任务连续失败', 1, 1440, 1, 3),
    'pod': ('平台工作负载持续异常', 1, 5, 1, 1),
    'disk': ('节点磁盘使用率', 85, 5, 1, 1),
    **{
        k: (k + ' 依赖不可用', 1, 5, 1, 3)
        for k in ('mysql', 'postgresql', 'kubernetes', 'qdrant', 'langfuse', 'prometheus')
    },
}


def condition(key, params):
    minutes = params['window_minutes']
    n = params['consecutive']
    pct = params['threshold']
    if key in ('agent', 'reranker'):
        return f'近 {minutes} 分钟失败率 ≥ {pct:g}%，至少 {params["min_samples"]} 次'
    if key == 'pod':
        return f'工作负载未就绪持续 {minutes} 分钟'
    if key == 'disk':
        return f'根文件系统使用率 > {pct:g}% 持续 {minutes} 分钟'
    if key == 'compensation':
        return '已确认实例资源补偿失败'
    scope = {'jobs': '同一计划任务', 'llm': '同一用户和模型版本', 'langfuse': '实际链路查询'}.get(key)
    return (f'近 {minutes} 分钟{scope}' if scope else '独立探测') + f'连续失败 {n} 次'


def seed(db):
    for key, (name, limit, minutes, samples, n) in RULES.items():
        if not db.get(Rule, key):
            db.add(
                Rule(
                    id=key,
                    name=name,
                    level='CRITICAL'
                    if key in ('mysql', 'postgresql', 'kubernetes', 'compensation', 'pod')
                    else 'WARNING',
                    threshold=limit,
                    window_minutes=minutes,
                    min_samples=samples,
                    consecutive=n,
                )
            )
    db.flush()


def observe(
    db, rule, scope, value, stamp, evidence=None, state=None, source=None, consecutive=None, measurement=None
):
    key = digest(rule.id, scope)
    check = db.get(Probe, key, with_for_update=True)
    if not check:
        check = Probe(id=key, rule_id=rule.id, scope_key=scope, streak=0, healthy_streak=0)
        db.add(check)
    previous = check.checked_at
    if previous and previous.replace(second=0, microsecond=0) >= stamp.replace(second=0, microsecond=0):
        return
    check.checked_at = stamp
    check.measurement = utc_json(
        dict(
            object=scope,
            sample_at=source[0] if source else stamp,
            window_minutes=rule.window_minutes,
            unit='%' if rule.id in ('agent', 'reranker', 'disk') else '次',
            value=value,
            reason=safe(evidence) if not source else None,
            source_id=source[1] if source else None,
            **(measurement or {}),
        )
    )
    if previous and stamp - previous > timedelta(minutes=2):
        check.since, check.streak, check.healthy_streak = None, 0, 0
    if source:
        observed, identity = source
        if check.source_at and (observed, identity) <= (check.source_at, check.source_id):
            # A window without fresh evidence cannot advance the recovery streak.
            check.state = 'no_new_data'
            check.measurement = {**check.measurement, 'value': None}
            check.value = None
            if rule.id in ('agent', 'reranker'):
                check.healthy_streak = 0
            return
        check.source_at, check.source_id = observed, identity
    if state or value is None:
        check.state, check.streak, check.since = state or 'unknown', 0, None
        check.healthy_streak, check.value = 0, None
        return
    check.value = value
    terminal = rule.id in ('jobs', 'llm')
    bad = value > rule.threshold if rule.id == 'disk' else value >= rule.threshold
    changed = check.state != ('abnormal' if bad else 'healthy')
    if changed or (rule.id == 'pod' and check.evidence != evidence):
        emit_event(
            'alerts',
            'dependency_observed',
            'warning' if bad else 'recovered' if check.state == 'abnormal' else 'succeeded',
            resource_id=scope,
            dependency=rule.id,
            reason=evidence,
            rule_id=rule.id,
            pod_uid=scope.split(':')[-1] if rule.id == 'pod' else None,
            job_uid=evidence if rule.id == 'jobs' else None,
        )
    check.evidence = safe(evidence)
    check.streak = int(value) if terminal else check.streak + 1 if bad else 0
    check.healthy_streak = 0 if bad else check.healthy_streak + 1
    if rule.id == 'jobs':
        check.terminal_failures = int(value)
    if consecutive is not None:
        check.streak = consecutive if bad else 0
        check.healthy_streak = 0 if bad else consecutive
    check.since = (check.since or stamp) if bad else None
    check.state = 'abnormal' if bad else 'healthy'
    check.measurement = {
        **check.measurement,
        'streak': check.streak,
        'duration_seconds': int((stamp - check.since).total_seconds()) if bad else 0,
    }
    active = db.scalar(sa.select(Alert).where(Alert.active_key == key).with_for_update())
    if active:
        active.latest_details = check.measurement
        active.last_at, active.value, active.evidence = stamp, value, check.evidence
    if bad and check.streak < rule.consecutive:
        return
    if bad and rule.id in ('disk', 'pod') and stamp - check.since < timedelta(minutes=rule.window_minutes):
        return
    if not bad and not terminal and rule.id != 'compensation' and check.healthy_streak < 2:
        return
    if active:
        if bad:
            return
        active.active_key, active.status, active.recovered_at = None, 'recovered', stamp
    elif bad:
        snapshot = {
            k: getattr(rule, k)
            for k in ('threshold', 'consecutive', 'min_samples', 'window_minutes', 'level', 'version')
        }
        active = Alert(
            id=uid(),
            active_key=key,
            status='firing',
            last_at=stamp,
            rule_id=rule.id,
            level=rule.level,
            scope_key=scope,
            value=value,
            threshold=rule.threshold,
            evidence=check.evidence,
            fired_value=value,
            fired_evidence=check.evidence,
            rule_snapshot=snapshot,
            trigger_details=check.measurement,
            latest_details=check.measurement,
        )
        db.add(active)
    else:
        return
    db.add(
        Notice(
            alert_id=active.id,
            kind=active.status,
            message=(
                RULES[rule.id][0]
                + (' · 已触发' if bad else ' · 已恢复')
                + ' · '
                + (check.measurement.get('display') or scope)
                + ' · '
                + condition(rule.id, active.rule_snapshot)
            )[:250],
        )
    )
    db.info.setdefault('events', []).append(
        (
            'alerts',
            'alert_transition',
            active.status,
            dict(
                level=rule.level if bad else 'INFO',
                rule_id=rule.id,
                resource_type='alert',
                resource_id=active.id,
                reason=check.evidence,
            ),
        )
    )


def terminal_sample(db, rule, scope, ordered):
    """Only terminal jobs beyond the last committed watermark count, even after Job deletion."""
    previous = db.get(Probe, digest(rule.id, scope))
    streak = previous.terminal_failures if previous else 0
    seen = set()
    latest = None
    for ended, job_id, status in sorted(ordered):
        ended = (
            ended.replace(tzinfo=None)
            if ended.tzinfo is None
            else ended.astimezone(timezone.utc).replace(tzinfo=None)
        )
        if job_id in seen or (rule.changed_at and ended < rule.changed_at):
            continue
        if previous and previous.source_at and (ended, job_id) <= (previous.source_at, previous.source_id):
            continue
        if (
            previous
            and previous.source_at
            and latest is None
            and ended - previous.source_at > timedelta(minutes=rule.window_minutes)
        ):
            streak = 0
        seen.add(job_id)
        streak = streak + 1 if status == 'Failed' else 0
        latest = ended, job_id
    if latest:
        return scope, streak, latest[1], None, latest
    return scope, None, None, 'no_new_data'


def ping(name):
    if name == 'mysql':
        with SessionLocal() as db:
            db.execute(sa.text('SELECT 1'))
    elif name == 'postgresql':
        if not cfg.checkpoint_db_password:
            return None
        import psycopg

        with psycopg.connect(
            host=cfg.checkpoint_db_host,
            port=cfg.checkpoint_db_port,
            dbname=cfg.checkpoint_db_name,
            user=cfg.checkpoint_db_user,
            password=cfg.checkpoint_db_password,
            connect_timeout=4,
            options='-c statement_timeout=3000',
        ) as db:
            db.execute('SELECT 1')
    elif name == 'qdrant':
        if not cfg.knowledge_retrieval_enabled:
            return None
        httpx.get(
            cfg.qdrant_url.rstrip('/') + '/collections', headers={'api-key': cfg.qdrant_api_key}, timeout=4
        ).raise_for_status()
    elif name == 'prometheus':
        httpx.get(str(cfg.prometheus_base_url).rstrip('/') + '/-/ready', timeout=4).raise_for_status()
    elif name == 'kubernetes':
        from app.services.instance_service import make_instance_clients

        make_instance_clients()[0].list_namespaced_pod('niu-service', limit=1, _request_timeout=4)
    return 0


def samples(db, rule, stamp):
    key = rule.id
    since = stamp - timedelta(minutes=rule.window_minutes)
    if rule.changed_at:
        since = max(since, rule.changed_at)
    if key in ('agent', 'reranker'):
        model = AgentRun if key == 'agent' else AgentModelCall
        terms = [
            model.finished_at >= since,
            model.finished_at < stamp,
            model.status.in_(['succeeded', 'failed', 'partial']),
        ]
        if key == 'reranker':
            terms.append(model.model_kind == 'reranker')
        counts = dict(
            db.execute(sa.select(model.status, sa.func.count()).where(*terms).group_by(model.status)).all()
        )
        total = sum(counts.values())
        stats = dict(
            source='助手终态记录' if key == 'agent' else '重排序实际调用',
            total=total,
            failed=counts.get('failed', 0),
            succeeded=counts.get('succeeded', 0),
            partial=counts.get('partial', 0),
            display='全平台',
        )
        if total < rule.min_samples:
            yield 'platform', None, None, 'insufficient_data' if total else 'no_samples', stats
        else:
            last = db.execute(
                sa.select(model.finished_at, model.id)
                .where(*terms)
                .order_by(model.finished_at.desc(), model.id.desc())
                .limit(1)
            ).one()
            yield 'platform', 100 * counts.get('failed', 0) / total, last.id, None, tuple(last), stats
    elif key == 'langfuse':
        if not (
            cfg.langfuse_base_url
            and cfg.langfuse_secret_key
            and (cfg.langfuse_project_id or cfg.langfuse_public_key)
        ):
            yield key, None, None, 'unconfigured'
            return
        # Never probe Langfuse from CronJob. These are real reads, excluding cache hits.
        rows = db.scalars(
            sa.select(Event)
            .where(
                Event.module == 'observability',
                Event.stage_code == 'trace_query',
                Event.occurred_at >= since,
                Event.occurred_at < stamp,
            )
            .order_by(Event.occurred_at.desc(), Event.id.desc())
            .limit(max(rule.consecutive, 2))
        ).all()
        if not rows:
            yield key, None, None, 'no_samples'
            return
        last = rows[0]
        count = 0
        for row in rows:
            if row.outcome != last.outcome:
                break
            count += 1
        totals = dict(
            db.execute(
                sa.select(Event.outcome, sa.func.count())
                .where(
                    Event.module == 'observability',
                    Event.stage_code == 'trace_query',
                    Event.occurred_at >= since,
                    Event.occurred_at < stamp,
                )
                .group_by(Event.outcome)
            ).all()
        )
        yield (
            key,
            int(last.outcome != 'succeeded'),
            last.id,
            None,
            (last.occurred_at, last.id),
            count,
            dict(
                source='非缓存链路查询',
                succeeded=totals.get('succeeded', 0),
                failed=totals.get('unavailable', 0),
                error=last.error_code,
            ),
        )
    elif key == 'llm':
        c, b = AgentModelCall, AgentModelBinding
        query = (
            sa.select(
                c.id,
                c.status,
                c.user_id,
                b.llm_version_id,
                c.finished_at,
                c.error_code,
                User.username,
                PersonalModelVersion.model_name,
                PersonalModelVersion.version,
            )
            .select_from(c)
            .join(b, b.run_id == c.run_id)
            .join(User, User.id == c.user_id)
            .join(PersonalModelVersion, PersonalModelVersion.id == b.llm_version_id)
            .where(
                c.model_kind == 'llm',
                c.finished_at >= since,
                c.finished_at < stamp,
                c.status.in_(['failed', 'succeeded', 'unknown']),
            )
            .order_by(c.finished_at.desc(), c.id.desc())
        )
        groups = {}
        for cid, status, user, version, finished, error, username, model, num in db.execute(query):
            scope = f'{user}:{version}'
            values = groups.setdefault(scope, [])
            if len(values) < rule.consecutive:
                values.append(
                    (
                        cid,
                        status,
                        finished,
                        dict(
                            source='模型调用',
                            display=f'{clean(username) or "账号"} · {clean(model) or "模型"} v{num}',
                            error=safe(error),
                        ),
                    )
                )
        for scope, rows in groups.items():
            streak = next((i for i, r in enumerate(rows) if r[1] != 'failed'), len(rows))
            yield (
                scope,
                streak,
                rows[0][0],
                'unknown' if rows[0][1] == 'unknown' else None,
                (rows[0][2], rows[0][0]),
                rows[0][3],
            )
    elif key == 'compensation':
        # Confirmation comes from the reconciler, only after cleanup and quota release commit.
        active = sa.select(Alert.fired_evidence).where(Alert.rule_id == key, Alert.active_key.is_not(None))
        events = db.scalars(
            sa.select(Event)
            .where(
                Event.module == 'instance',
                Event.outcome.in_(['compensation_failed', 'compensation_verified']),
                sa.or_(Event.occurred_at >= since, Event.id.in_(active)),
            )
            .order_by(Event.occurred_at.desc(), Event.id.desc())
        )
        seen = set()
        for row in events:
            scope = (row.namespace or 'unknown') + ':' + (row.resource_id or row.id)
            if scope in seen:
                continue
            seen.add(scope)
            yield (
                scope,
                int(row.outcome == 'compensation_failed'),
                row.id,
                None,
                (row.occurred_at, row.id),
                dict(
                    source='实例资源补偿',
                    display=row.resource_name or row.resource_id,
                    owner=(row.business or {}).get('owner'),
                    stage=row.stage_code,
                    namespace=row.namespace,
                ),
            )
    elif key == 'disk':
        from app.services.monitoring.prometheus_provider import disk_usage

        values, warned, collected = disk_usage()
        for node, value in values.items():
            yield (
                safe(node) or digest(node),
                None if warned else value,
                None,
                'unavailable' if warned else None,
                (collected.replace(tzinfo=None), safe(node) or digest(node)),
                dict(source='Prometheus 根挂载点', display=safe(node)),
            )
    elif key in ('pod', 'jobs'):
        from kubernetes import client
        from app.services.instance_service import make_instance_clients

        core, apps = make_instance_clients()
        allowed = {s.split(':')[-1] for s in cfg.workload_controller_allowlist.split(',')}
        if key == 'jobs':
            allowed.update(('mini-paas-alerts', 'mini-paas-log-cleanup'))
            jobs = client.BatchV1Api().list_namespaced_job('niu-service', _request_timeout=5).items
            grouped = {}
            names = {}
            for job in jobs:
                for owner in job.metadata.owner_references or []:
                    if owner.kind != 'CronJob' or owner.name not in allowed:
                        continue
                    for cond in job.status.conditions or []:
                        if (
                            cond.type in ('Complete', 'Failed')
                            and cond.status == 'True'
                            and cond.last_transition_time
                        ):
                            names[job.metadata.uid] = safe(job.metadata.name)
                            grouped.setdefault(owner.name, []).append(
                                (cond.last_transition_time, job.metadata.uid, cond.type)
                            )
            for scope, rows in grouped.items():
                rows = [r for r in rows if r[0].astimezone(timezone.utc).replace(tzinfo=None) >= since]
                result = terminal_sample(db, rule, scope, rows)
                if result[2]:
                    status = max(rows)[2]
                    emit_event(
                        'jobs',
                        'job_terminal',
                        'failed' if status == 'Failed' else 'succeeded',
                        job_uid=result[2],
                        job_name=names[result[2]],
                        resource_name=scope,
                    )
                yield (
                    *result,
                    dict(
                        source='Kubernetes Job',
                        job_name=names.get(result[2]),
                        display=scope,
                        terminal=max(rows)[2] if rows else None,
                    ),
                )
        else:
            for ns in ('niu-service', 'kube-system'):
                for pod in core.list_namespaced_pod(ns, _request_timeout=5).items:
                    owners = pod.metadata.owner_references or []
                    if (
                        not pod.metadata.uid
                        or pod.metadata.deletion_timestamp
                        or any(o.kind == 'Job' for o in owners)
                        or pod.status.phase == 'Succeeded'
                    ):
                        continue
                    if ns == 'niu-service' and not any(
                        o.name == n or o.name.startswith(n + '-') for n in allowed for o in owners
                    ):
                        continue
                    reason = pod.status.phase
                    for c in (pod.status.init_container_statuses or []) + (
                        pod.status.container_statuses or []
                    ):
                        if not c.state:
                            continue
                        problem = c.state.waiting or c.state.terminated
                        if problem and problem.reason == 'Completed':
                            continue
                        if problem and problem.reason:
                            reason = problem.reason
                    ready = any(c.type == 'Ready' and c.status == 'True' for c in pod.status.conditions or [])
                    if not ready and reason in ('Pending', 'Running'):
                        unscheduled = next(
                            (
                                c
                                for c in pod.status.conditions or []
                                if c.type == 'PodScheduled' and c.status == 'False'
                            ),
                            None,
                        )
                        if unscheduled:
                            reason = unscheduled.reason or 'Unscheduled'
                    yield (
                        ns + ':' + pod.metadata.uid,
                        None if not reason or reason == 'Unknown' else int(not ready),
                        reason,
                        None,
                        dict(
                            source='Kubernetes',
                            display=safe(pod.metadata.name),
                            controller=safe(owners[0].name) if owners else None,
                            namespace=ns,
                            node=safe(pod.spec.node_name),
                            ready=ready,
                            pod_uid=safe(pod.metadata.uid),
                        ),
                    )
    else:
        try:
            value = ping(key)
            yield key, value, None, 'unconfigured' if value is None else None, dict(source='只读健康探测')
        except Exception as exc:
            from .system_logs import classify_error

            error = classify_error(exc, 'probe', key)
            yield (
                key,
                1,
                type(exc).__name__,
                None,
                dict(
                    source='只读健康探测',
                    error=error['diagnostic_code']
                    if error['diagnostic_code'] != 'UNKNOWN'
                    else type(exc).__name__,
                    http_status=error['http_status'],
                ),
            )


def evaluate():
    if not cfg.system_alerts_enabled:
        return
    from time import monotonic

    deadline = monotonic() + cfg.system_alert_timeout_seconds
    stamp = now()
    try:
        with SessionLocal.begin() as db:
            seed(db)
            run_id = uid()
            expected = sum(r.enabled for r in db.scalars(sa.select(Rule)) if r.id in RULES)
            db.add(Evaluation(id=run_id, created_at=stamp, state='running', expected=expected))
    except sa.exc.SQLAlchemyError:
        # Storage is unavailable. Do not synthesize any checks or notifications.
        for name in ('postgresql', 'kubernetes', 'qdrant', 'prometheus'):
            if monotonic() >= deadline:
                break
            try:
                result = 'disabled' if ping(name) is None else 'healthy'
            except Exception as exc:
                result = type(exc).__name__
            print(f'alert_probe storage=unavailable dependency={name} result={result}')
        raise
    results = {}
    state = 'failed'
    try:
        _evaluate_rules(stamp, deadline, results)
        state = (
            'timeout'
            if 'timeout' in results.values()
            else 'partial'
            if 'failed' in results.values()
            else 'completed'
        )
    finally:
        finished = now()
        print(f'alert_evaluation state={state} rules={results}')
        with SessionLocal.begin() as db:
            record = db.get(Evaluation, run_id)
            record.results = results
            record.state = state
            record.finished_at = finished
            record.duration_ms = int((finished - stamp).total_seconds() * 1000)
    if state != 'completed':
        return 1


def _evaluate_rules(stamp, deadline, results):
    from time import monotonic

    for name in RULES:
        if monotonic() >= deadline:
            emit_event('alerts', 'evaluation_deadline', 'warning', rule_id=name)
            with SessionLocal.begin() as db:
                for remaining in db.scalars(
                    sa.select(Rule).where(Rule.id.not_in(list(results))).with_for_update()
                ):
                    results[remaining.id] = 'timeout' if remaining.enabled else 'disabled'
                    if remaining.enabled and (not remaining.evaluated_at or remaining.evaluated_at < stamp):
                        remaining.evaluation_state = 'timeout'
            break
        results[name] = 'skipped'
        try:
            with SessionLocal() as db:
                rule = db.get(Rule, name)
                if not rule.enabled:
                    results[name] = 'disabled'
                    continue
                started = monotonic()
                rows = list(samples(db, rule, stamp))
                duration = int((monotonic() - started) * 1000)
                version = rule.version
            with SessionLocal.begin() as db:
                rule = db.get(Rule, name, with_for_update=True)
                if not rule.enabled or rule.version != version:
                    continue
                if rule.evaluated_at and rule.evaluated_at.replace(second=0, microsecond=0) >= stamp.replace(
                    second=0, microsecond=0
                ):
                    continue
                rule.evaluated_at = stamp
                rule.evaluation_state = 'checked' if rows else 'no_samples'
                if monotonic() > deadline:
                    results[name] = 'timeout'
                    rule.evaluation_state = 'timeout'
                    continue
                seen = set()
                for scope, value, evidence, state, *extra in rows:
                    seen.add(scope)
                    measurement = extra.pop() if extra and isinstance(extra[-1], dict) else {}
                    observe(
                        db,
                        rule,
                        scope,
                        value,
                        stamp,
                        evidence,
                        state,
                        *extra,
                        measurement=dict(measurement, duration_ms=duration),
                    )
                for probe in db.scalars(sa.select(Probe).where(Probe.rule_id == name)):
                    if probe.scope_key not in seen:
                        observe(db, rule, probe.scope_key, None, stamp, state='no_samples')
            results[name] = 'completed'
        except Exception as exc:
            results[name] = 'failed'
            with SessionLocal.begin() as db:
                rule = db.get(Rule, name, with_for_update=True)
                if rule and (not rule.evaluated_at or rule.evaluated_at < stamp):
                    rule.evaluated_at, rule.evaluation_state = stamp, 'unavailable'
                    for check in db.scalars(sa.select(Probe).where(Probe.rule_id == name)):
                        observe(db, rule, check.scope_key, None, stamp)
            emit_event('alerts', 'evaluation', 'failed', error=exc, rule_id=name)


def cleanup():
    from time import monotonic
    from app.models.system_logs import Action

    deadline = monotonic() + 90
    stamp = now()
    cutoff = stamp - timedelta(days=cfg.system_error_retention_days)
    with SessionLocal.begin() as db:
        ids = db.scalars(sa.select(Evaluation.id).where(Evaluation.created_at < cutoff).limit(5000)).all()
        if ids:
            db.execute(sa.delete(Evaluation).where(Evaluation.id.in_(ids)))
        old = db.scalars(
            sa.select(Alert.id).where(Alert.status == 'recovered', Alert.recovered_at < cutoff).limit(500)
        ).all()
        notices = sa.select(Notice.id).where(Notice.alert_id.in_(old))
        db.execute(sa.delete(Receipt).where(Receipt.notice_id.in_(notices)))
        db.execute(sa.delete(Notice).where(Notice.alert_id.in_(old)))
        db.execute(sa.delete(Alert).where(Alert.id.in_(old)))
        old = db.scalars(
            sa.select(Incident.id)
            .where(Incident.status == 'resolved', Incident.resolved_at < cutoff)
            .limit(500)
        ).all()
        db.execute(sa.delete(Action).where(Action.incident_id.in_(old)))
        db.execute(sa.delete(Incident).where(Incident.id.in_(old)))
    for days, where in [
        (cfg.system_access_retention_days, sa.and_(Event.stage_code == 'request', Event.level == 'INFO')),
        (cfg.system_log_retention_days, Event.level.in_(['DEBUG', 'INFO'])),
        (cfg.system_warning_retention_days, Event.level == 'WARNING'),
        (cfg.system_error_retention_days, Event.level.in_(['ERROR', 'CRITICAL'])),
    ]:
        for _ in range(20):
            if monotonic() > deadline:
                return
            with SessionLocal.begin() as db:
                keep = sa.select(Incident.id).where(Incident.active_key.is_not(None))
                ids = db.scalars(
                    sa.select(Event.id)
                    .where(
                        where,
                        Event.occurred_at < stamp - timedelta(days=days),
                        sa.or_(Event.incident_id.is_(None), Event.incident_id.not_in(keep)),
                        Event.id.not_in(
                            sa.select(Alert.evidence).where(
                                Alert.active_key.is_not(None), Alert.evidence.is_not(None)
                            )
                        ),
                    )
                    .limit(500)
                ).all()
                if not ids:
                    break
                db.execute(sa.delete(Event).where(Event.id.in_(ids)))
