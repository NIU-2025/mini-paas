"""Bounded, independent local event writer."""

import atexit
import asyncio
import hashlib
import logging
import queue
import re
import threading
import time
from contextvars import ContextVar
from contextlib import contextmanager
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from app.models.system_logs import Event, Incident, now, uid
from app.core.config import settings

context = ContextVar('system_event_context', default={})
logger = logging.getLogger('mini.events')
pending = queue.Queue(settings.system_log_queue_size)
stop = threading.Event()
lock = threading.Lock()
worker = None
dropped = 0
last_write = None


def digest(*parts):
    return hashlib.sha256('|'.join(map(str, parts)).encode()).hexdigest()


def safe(value):
    if value is None:
        return None
    value = str(value)
    if not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,128}', value) or re.search(
        r'(?i)sk-|bearer|eyJ[A-Za-z0-9_-]+\.', value
    ):
        return None
    return value


@contextmanager
def bind(**kw):
    token = context.set({**context.get(), **kw})
    try:
        yield
    finally:
        context.reset(token)


def classify_error(exc, stage, dependency=None, code=None):
    kind = type(exc).__name__ if exc else None
    status = (
        getattr(exc, 'status_code', None)
        or getattr(getattr(exc, 'response', None), 'status_code', None)
        or getattr(exc, 'status', None)
    )
    if type(status) is not int or not 100 <= status <= 599:
        status = None
    if kind == 'ApiException':
        dependency = 'kubernetes'
    if isinstance(exc, (OperationalError, IntegrityError)):
        dependency = dependency or 'mysql'
    machine = safe(getattr(exc, 'code', None))
    # External provider codes may contain arbitrary text. Only interpret known codes.
    category = code or 'UNKNOWN'
    if dependency == 'postgresql' and exc:
        category = {
            '28P01': 'PG_AUTH',
            '40001': 'PG_TRANSACTION',
            '40P01': 'PG_DEADLOCK',
            '42P01': 'CHECKPOINT_SCHEMA',
        }.get(getattr(exc, 'sqlstate', None), 'CHECKPOINT_UNAVAILABLE')
    if kind in ('TimeoutError', 'ReadTimeout', 'ConnectTimeout', 'WriteTimeout', 'PoolTimeout'):
        category = 'TIMEOUT'
    if kind in ('CancelledError', 'RunCancelled', 'GeneratorExit'):
        category = 'CANCELLED'
    elif dependency == 'kubernetes' and status:
        category = {403: 'K8S_RBAC', 404: 'K8S_NOT_FOUND', 409: 'K8S_CONFLICT', 422: 'K8S_INVALID'}.get(
            status, 'K8S_HTTP'
        )
    elif dependency in ('llm', 'reranker', 'embedding') and status:
        category = {
            400: 'MODEL_INPUT',
            401: 'MODEL_AUTH',
            402: 'MODEL_PAYMENT_REJECTED',
            403: 'MODEL_FORBIDDEN',
            404: 'MODEL_NOT_FOUND',
            422: 'MODEL_PROTOCOL',
            429: 'MODEL_RATE_LIMIT',
        }.get(status, 'MODEL_SERVER' if status >= 500 else 'MODEL_HTTP')
    elif kind == 'BudgetError':
        category = machine or 'INPUT_BUDGET_EXCEEDED'
    elif isinstance(exc, IntegrityError):
        category = 'DB_CONSTRAINT'
    elif isinstance(exc, OperationalError):
        errno = getattr(exc.orig, 'args', (None,))[0] if exc.orig.args else None
        category = {1213: 'DB_DEADLOCK', 1045: 'DB_AUTH', 2003: 'DB_CONNECT', 1205: 'DB_LOCK_TIMEOUT'}.get(
            errno, 'DB_OPERATION'
        )
    elif kind and 'Timeout' in kind:
        category = 'TIMEOUT'
    elif kind in ('ValidationError', 'JSONDecodeError', 'APIResponseValidationError'):
        category = 'RESPONSE_INVALID'
    elif kind in (
        'RemoteProtocolError',
        'ReadError',
        'APIConnectionError',
        'ConnectError',
        'SSLError',
        'gaierror',
    ):
        category = {'gaierror': 'DNS', 'SSLError': 'TLS', 'RemoteProtocolError': 'STREAM_INTERRUPTED'}.get(
            kind, 'NETWORK'
        )
    if kind == 'ModelDestinationError':
        category = 'MODEL_NETWORK_POLICY'
    elif kind == 'ModelConfigError':
        category = 'MODEL_CONFIG_UNAVAILABLE'
    elif (
        kind in ('OperationalError', 'InterfaceError')
        and dependency == 'postgresql'
        and getattr(exc, 'sqlstate', None) == '28P01'
    ):
        category = 'PG_AUTH'
    elif kind in ('ConnectError', 'APIConnectionError', 'OperationalError'):
        root = exc
        for _ in range(6):
            root = (
                getattr(root, 'orig', None)
                or getattr(root, '__cause__', None)
                or getattr(root, '__context__', None)
            )
            if root is None:
                break
            if type(root).__name__ == 'gaierror':
                category = 'DNS'
                break
            if type(root).__name__ in ('SSLError', 'SSLCertVerificationError'):
                category = 'TLS'
                break
    if machine == 'context_length_exceeded' and dependency in ('llm', 'embedding', 'reranker'):
        category = 'MODEL_CONTEXT_LIMIT'
    category = safe(category) or 'UNKNOWN'
    facts = [f'阶段 {stage}', category]
    if dependency:
        facts.append(dependency)
    if status:
        facts.append(f'HTTP {status}')
    if kind:
        facts.append(kind)
    cause, check = {
        'MODEL_RATE_LIMIT': ('服务商限流或并发限制', '核对服务商请求配额和并发记录'),
        'MODEL_AUTH': ('凭据过期或配置不匹配', '检查模型配置版本和密钥有效性'),
        'K8S_RBAC': ('服务账号缺少资源访问权限', '核对命名空间与 RBAC 绑定'),
        'K8S_CONFLICT': ('资源版本发生变化', '重新读取资源版本并核对变更'),
        'DNS': ('解析服务不可用或记录异常', '从请求所在容器检查目标域名解析'),
        'TLS': ('证书链或主机名不匹配', '核对 TLS 证书有效期和信任链'),
        'NETWORK': ('目标不可达或连接被拒绝', '检查 DNS、网络策略和服务端点'),
        'MODEL_NETWORK_POLICY': ('模型目的地址未通过校验', '检查 DNS 返回值与显式代理配置'),
        'MODEL_INPUT': ('输入参数不兼容', '检查模型协议和结构化输出支持'),
        'MODEL_PAYMENT_REJECTED': ('服务商拒绝计费请求', '依据服务商账单与错误码确认具体含义'),
        'MODEL_SERVER': ('服务商暂时异常', '核对请求编号和服务商状态'),
        'MODEL_CONTEXT_LIMIT': ('输入长度超出模型上限', '检查历史和证据预算'),
        'K8S_NOT_FOUND': ('资源已删除或目标不正确', '核对命名空间和资源 UID'),
        'K8S_INVALID': ('资源配置未通过校验', '核对服务端 dry-run 结果'),
        'CHECKPOINT_UNAVAILABLE': ('检查点连接或版本异常', '核对 PostgreSQL 连通性和迁移状态'),
        'DB_AUTH': ('数据库凭据或授权不匹配', '检查 Secret 与数据库账号权限'),
        'DB_CONNECT': ('数据库连接不可用', '核对 MySQL 服务端点、DNS 和端口'),
        'INTENT_JSON_INVALID': ('模型返回非标准 JSON', '检查结构化输出支持和截断状态'),
        'TIMEOUT': ('依赖响应慢或网络不稳定', '检查实际耗时、超时上限和依赖状态'),
        'DB_DEADLOCK': ('并发事务锁冲突', '核对事务顺序和锁等待'),
        'MODEL_FORBIDDEN': ('服务商访问策略限制', '核对模型授权范围'),
        'RESPONSE_INVALID': ('返回结构与协议不符', '核对返回格式和输出上限'),
    }.get(category, ('原因尚未确认', '核对该阶段关联事件、依赖健康与最近配置变更'))
    return dict(
        diagnostic_code=category,
        stage=stage,
        dependency=dependency,
        http_status=status,
        exception_type=kind,
        safe_summary=' · '.join(facts),
        confirmed_facts=facts,
        possible_causes=[cause],
        suggested_checks=[check],
        retryable=True if status in (429, 502, 503, 504) or category == 'TIMEOUT' else None,
    )


def store(db, event):
    if db.get(Event, event.id):
        return
    db.add(event)
    db.flush()
    if (
        event.level not in ('ERROR', 'CRITICAL')
        or event.cause_event_id
        or event.error_code
        in ('FORBIDDEN', 'NOT_FOUND', 'INVALID_ARGUMENTS', 'CANCELLED', 'APPROVAL_EXPIRED')
    ):
        return
    fp = digest(event.module, event.stage_code, event.error_code, event.exception_type, event.dependency)
    group = db.scalar(select(Incident).where(Incident.active_key == fp).with_for_update())
    if group is None:
        group = Incident(
            id=uid(),
            active_key=fp,
            fingerprint=fp,
            module=event.module,
            error_code=event.error_code,
            exception_type=event.exception_type,
            dependency=event.dependency,
            first_at=event.occurred_at,
            last_at=event.occurred_at,
        )
        db.add(group)
    else:
        group.count += 1
        group.version += 1
        group.first_at = min(group.first_at, event.occurred_at)
    if event.occurred_at >= group.last_at:
        group.last_at, group.last_event_id = event.occurred_at, event.id
    event.fingerprint, event.incident_id = fp, group.id


def fallback(item):
    global dropped
    dropped += 1
    if item['level'] in ('ERROR', 'CRITICAL', 'WARNING'):
        logger.warning(
            'event_fallback id=%s module=%s code=%s', item['id'], item['module'], item['event_code']
        )


def write(batch):
    global last_write
    from app.db.session import SessionLocal

    for attempt in range(3):
        try:
            with SessionLocal.begin() as db:
                from .log_business import enrich

                enrich(db, batch)
                for fields in batch:
                    store(db, Event(**fields))
            last_write = now()
            return
        except (IntegrityError, OperationalError):
            time.sleep(0.05 * (attempt + 1))
        except Exception:
            break
    for fields in batch:
        fallback(fields)


def drain():
    while not stop.is_set() or not pending.empty():
        try:
            batch = [pending.get(timeout=0.25)]
        except queue.Empty:
            continue
        while len(batch) < settings.system_log_batch_size and not pending.empty():
            batch.append(pending.get_nowait())
        write(batch)


def start():
    global worker
    with lock:
        if worker and worker.is_alive():
            return
        stop.clear()
        worker = threading.Thread(target=drain, daemon=True, name='system-events')
        worker.start()


def close():
    stop.set()
    if worker:
        worker.join(3)


atexit.register(close)
IDS = 'http_request_id correlation_id run_id conversation_id operation_id step_id tool_call_id trace_id observation_id provider_request_id resource_type resource_id namespace pod_uid job_uid cause_event_id'.split()


def emit_event(
    module, stage, outcome, *, level=None, error=None, dependency=None, code=None, event_id=None, **kw
):
    try:
        if module == 'agent' and outcome in ('degraded', 'warning') and 'health' in context.get():
            context.get()['health']['degraded'] = True
            context.get()['health']['fallback'] = True
        if not settings.system_logs_enabled:
            return
        attrs = {**context.get(), **{k: v for k, v in kw.items() if v is not None}}
        if stage == 'request' and '/logs/' in attrs.get('route', ''):
            module = 'logs'
        if (
            stage == 'request'
            and code in ('AUTH_LOGIN_FAILED', 'AUTH_USER_DISABLED', 'AUTH_USER_UNVERIFIED')
            and attrs.get('route', '').endswith('/auth/login')
        ):
            stage = 'login'
        if error is not None and type(error).__name__ == 'ApiException':
            dependency = 'kubernetes'
        failed = outcome in ('failed', 'interrupted', 'unavailable', 'timed_out', 'compensation_failed')
        if outcome == 'compensation_failed':
            level = 'CRITICAL'
        level = level or (
            'ERROR'
            if failed
            else 'WARNING'
            if outcome in ('warning', 'denied', 'degraded', 'unknown')
            else 'INFO'
        )
        order = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
        if level not in order or order.index(level) < order.index(settings.system_log_min_level):
            return
        if level == 'DEBUG' and not settings.system_log_debug:
            return
        detail = classify_error(error, stage, dependency, code) if error or code or failed else {}
        event_id = event_id or uid()
        values = dict(
            id=event_id,
            occurred_at=now(),
            module=safe(module),
            stage_code=safe(stage),
            event_code=safe(stage),
            outcome=safe(outcome),
            level=level,
            message=f'{safe(stage)} · {safe(outcome)}',
            dependency=safe(detail.get('dependency', dependency)),
            error_code=detail.get('diagnostic_code'),
            exception_type=safe(detail.get('exception_type')),
            **{k: safe(attrs.get(k)) for k in IDS},
        )
        for k in ('actor_user_id', 'target_user_id', 'duration_ms', 'http_status'):
            v = attrs.get(k, detail.get(k))
            if type(v) is int and v >= 0:
                values[k] = v
        values['attributes'] = {
            k: safe(attrs[k])
            for k in ('method', 'tool', 'model_kind', 'attempt', 'reason', 'count', 'rule_id')
            if k in attrs and safe(attrs[k])
        }
        route = attrs.get('route')
        if route and re.fullmatch(r'[a-zA-Z0-9_/{.}:-]{1,200}', route):
            values['attributes']['route'] = route
        from .log_business import prepare

        prepare(values, attrs)
        if not worker or not worker.is_alive():
            start()
        try:
            pending.put_nowait(values)
        except queue.Full:
            fallback(values)
        return event_id
    except Exception:
        logger.warning('event collection unavailable')


class RequestLog:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        request_id = uid()
        started = time.monotonic()
        status = 500
        cause = None

        async def respond(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
                message.setdefault('headers', []).append((b'x-request-id', request_id.encode()))
            if message['type'] == 'websocket.accept':
                status = 101
                emit_event(
                    'terminal',
                    'socket_accepted',
                    'started',
                    resource_id=scope.get('path_params', {}).get('instance_id'),
                )
            if message['type'] == 'websocket.close':
                status = 403 if message.get('code', 1000) != 1000 else 200
            await send(message)

        with bind(http_request_id=request_id, correlation_id=request_id):
            try:
                await self.app(scope, receive, respond)
            except asyncio.CancelledError:
                status = 499
                raise
            except Exception as exc:
                status = 500
                cause = emit_event('http', 'unhandled', 'failed', error=exc, http_status=500)
                raise
            finally:
                path = getattr(scope.get('route'), 'path', '')
                method = scope.get('method', 'WS')
                if (
                    path
                    and not path.startswith('/health')
                    and (
                        status >= 400
                        or method != 'GET'
                        or '/logs' not in path
                        and not re.search('metrics|status|steps|runs|notifications|poll|stream|events', path)
                    )
                ):
                    module = 'terminal' if method == 'WS' else path.strip('/').split('/')[0]
                    emit_event(
                        module,
                        'disconnect' if method == 'WS' else 'request',
                        'failed' if status >= 500 else 'denied' if status >= 400 else 'succeeded',
                        code=context.get().get('auth_failure'),
                        method=method,
                        route=path,
                        http_status=status,
                        cause_event_id=cause,
                        duration_ms=int((time.monotonic() - started) * 1000),
                    )


def origin(exc):
    for _ in range(6):
        if not exc:
            break
        if getattr(exc, '_mini_failure', None):
            return exc._mini_failure
        exc = getattr(exc, '__cause__', None) or getattr(exc, '__context__', None)


def failure(exc):
    health = context.get().get('health')
    if health is not None:
        health['primary'] = origin(exc) or (None, emit_event('agent', 'run_exception', 'failed', error=exc))


def finish_health(run, status):
    health = context.get().get('health', {})
    run.health_status = (
        ('degraded' if health.get('degraded') else health.get('data_quality','normal'))
        if status == 'succeeded'
        else ('partial' if status in ('partially_succeeded', 'partial', 'partial_success') else status)
    )
    if (
        status == 'succeeded'
        and health.get('recovered')
        and not health.get('data_quality')
        and not health.get('fallback')
        and not health.get('unresolved')
    ):
        run.health_status = 'recovered'
    if status == 'failed' and health.get('primary'):
        run.failure_step_id, run.failure_event_id = health['primary']


def diagnostic_view(stage, code, dependency, status, kind):
    # Rebuild explanatory text from the local catalog, never forward stored free text.
    info = classify_error(None, stage, safe(dependency), safe(code))
    if type(status) is int and 100 <= status <= 599:
        info['http_status'] = status
        info['confirmed_facts'].append(f'HTTP {status}')
        if status in (429, 502, 503, 504):
            info['retryable'] = True
    if safe(kind):
        info['exception_type'] = kind
        info['confirmed_facts'].append(kind)
    info['safe_summary'] = ' · '.join(info['confirmed_facts'])
    from .log_business import AUTH

    if code in AUTH or status in (401, 403) and not dependency and stage == 'request':
        info['confirmed_facts'].append(AUTH.get(code, '身份认证未通过' if status == 401 else '请求被拒绝'))
        info['suggested_checks'] = [
            '查看同类拒绝频率和登录失效后的轮询行为' if status == 401 else '核对操作账号及所需角色'
        ]
        info['possible_causes'] = []
        info['safe_summary'] = ' · '.join(info['confirmed_facts'])
    return info


def diagnosis(db, run):
    from app.models.agent import AgentTraceStep as Step

    operations = []
    if getattr(run, 'graph_version', None) == 'multi-op-v1':
        from app.models.agent import AgentOperationPlan as Plan, AgentOperationPlanItem as Item

        query = (
            select(Item.sequence_no, Item.action_type, Item.operation_id, Item.status, Item.error_code)
            .join(Plan, Plan.id == Item.plan_id)
            .where(Plan.run_id == run.id, Plan.user_id == run.user_id)
            .order_by(Item.sequence_no)
        )
        operations = [
            dict(sequence=seq, action=safe(action), operation_id=op, status=status, error_code=safe(code))
            for seq, action, op, status, code in db.execute(query)
        ]
    steps = db.scalars(
        select(Step)
        .where(Step.run_id == run.id, Step.user_id == run.user_id)
        .order_by(Step.started_at, Step.id)
    ).all()
    from app.agent.diagnostic_evidence import project
    failures, warnings, recovered, unavailable = [], [], [], []
    affected = {}
    by_id = {s.id:s for s in steps}
    for step in steps:
        detail = getattr(step,'error_detail',None)
        root = detail.get('cause_step_id') if isinstance(detail,dict) else None
        child = by_id.get(root) if isinstance(root,str) else None
        seen = set()
        while child and child.id not in seen:
            seen.add(child.id)
            parent = getattr(child,'parent_step_id',None)
            if parent==step.id and root!=step.id:
                affected.setdefault(root,[]).append(step)
                break
            child=by_id.get(parent)
    propagated = {p.id for parents in affected.values() for p in parents}
    primary = None
    for s in steps:
        if s.stage_code == 'router_format_retry' and s.status == 'succeeded':
            recovered.append(
                dict(
                    step_id=s.id,
                    event_id=s.event_id,
                    stage=s.stage_code,
                    source='step',
                    status='recovered',
                    diagnostic_code='FORMAT_RETRY_SUCCESS',
                    confirmed_facts=['普通模式重试成功'],
                    possible_causes=['结构化参数不兼容'],
                    suggested_checks=['核对模型协议支持'],
                )
            )
            continue
        evidence = project(s.stage_code,getattr(s,'details',None))
        if s.id in propagated:
            continue
        if s.status not in ('failed', 'warning', 'unknown', 'recovered') and not s.error_detail and not evidence.get('quality'):
            continue
        detail = s.error_detail if isinstance(s.error_detail, dict) else {}
        info = diagnostic_view(
            s.stage_code,
            detail.get('diagnostic_code') or s.error_code,
            detail.get('dependency'),
            detail.get('http_status'),
            detail.get('exception_type'),
        )
        info.update(step_id=s.id, event_id=s.event_id, status=s.status, source='step')
        info.update(evidence,affected_steps=[dict(step_id=p.id,stage=p.stage_code) for p in affected.get(s.id,[])])
        if 'budget' in evidence:
            info.update(confirmed_facts=['内部输入预算校验未通过'],safe_summary='内部预算校验未通过',
                        possible_causes=[],suggested_checks=['核对触发范围、实测值和该次运行的限额'])
        if 'quality' in evidence:
            q=evidence['quality']
            info.update(confirmed_facts=[q['fact']],safe_summary=q['fact'],possible_causes=[],
                        suggested_checks=[q['check']] if q['check'] else [],diagnostic_code=q['code'])
            if not q['action']:
                unavailable.append(info)
                continue
        if s.id == run.failure_step_id or any(p.id==run.failure_step_id for p in affected.get(s.id,[])):
            primary = info
        (warnings if s.status == 'warning' else recovered if s.status == 'recovered' else failures).append(
            info
        )
    if not primary and run.failure_event_id:
        event = db.get(Event, run.failure_event_id)
        if event and event.run_id == run.id and event.actor_user_id in (None, run.user_id):
            primary = diagnostic_view(
                event.stage_code, event.error_code, event.dependency, event.http_status, event.exception_type
            )
            primary.update(step_id=None, event_id=event.id, status=event.outcome, source='event')
            failures.insert(0, primary)
    health = run.health_status or 'unknown'
    if any(row['diagnostic_code'] == 'FORMAT_RETRY_SUCCESS' for row in recovered):
        original = next(
            (
                row
                for row in failures
                if row['stage'] == 'prompt_router' and row['http_status'] in (400, 422) and row is not primary
            ),
            None,
        )
        if original:
            failures.remove(original)
            recovered.insert(0, dict(original, status='recovered'))
    return dict(
        run_id=run.id,
        operations=operations,
        run_status=run.status,
        health_status=health,
        primary_failure=primary,
        principal=primary or next(iter(warnings or failures or unavailable),None),
        unavailable_steps=unavailable,
        failure_steps=failures,
        degraded_steps=warnings,
        recovered_steps=recovered,
        unresolved_failures=failures,
        log_coverage='recorded' if primary or any(s.event_id for s in steps) else 'unknown',
        safe_summary=primary['safe_summary']
        if primary
        else '历史运行未采集'
        if health == 'unknown'
        else '操作计划部分完成，请核对各项执行结果'
        if health == 'partial'
        else '根因尚未确认'
        if failures or health in ('failed', 'interrupted')
        else '部分数据不可用或不完整'
        if unavailable and not warnings
        else '部分步骤发生降级'
        if warnings or health == 'degraded'
        else '重试成功，已恢复'
        if recovered
        else '未发现已记录的失败步骤',
    )


MODULES = {
    'users': 'auth',
    'roles': 'auth',
    'user_resource_quotas': 'quota',
    'instances': 'instance',
    'instance_resource_allocations': 'quota',
    'image_build_tasks': 'build',
    'operation_audits': 'platform',
    'agent_runs': 'agent',
    'agent_operation_plans': 'approval',
    'agent_operation_plan_items': 'approval',
    'agent_tool_executions': 'tool',
    'embedding_generations': 'embedding',
    'knowledge_ingestion_jobs': 'ingestion',
    'knowledge_report_runs': 'report',
    'knowledge_daily_snapshots': 'snapshot',
    'knowledge_documents': 'knowledge',
    'knowledge_document_versions': 'knowledge',
    'knowledge_indexes': 'index',
    'personal_model_current': 'model',
    'personal_model_versions': 'model',
    'container_images': 'registry',
    'embedding_build_versions': 'embedding',
    'knowledge_audits': 'knowledge',
}


def install(factory):
    from sqlalchemy import event

    @event.listens_for(factory, 'before_flush')
    def health(db, *_):
        for obj in db.new.union(db.dirty):
            if getattr(obj, '__tablename__', None) == 'agent_runs':
                from sqlalchemy import inspect

                if obj not in db.new and not inspect(obj).attrs.status.history.has_changes():
                    continue
                status = obj.status
                if status in (
                    'running',
                    'queued',
                    'awaiting_approval',
                    'preparing_approval',
                    'resume_pending',
                    'resuming',
                    'executing',
                ):
                    obj.health_status = 'in_progress'
                elif status and obj.health_status in (None, 'in_progress'):
                    finish_health(obj, status)

    @event.listens_for(factory, 'after_flush')
    def changes(db, *_):
        try:
            for obj in db.new.union(db.dirty).union(db.deleted):
                table = getattr(obj, '__tablename__', None)
                if table not in MODULES or (obj in db.dirty and not db.is_modified(obj)):
                    continue
                data = vars(obj)
                state = (
                    data.get('execution_status')
                    or data.get('operation_status')
                    or data.get('creation_status')
                    or data.get('status')
                    or data.get('phase')
                    or 'updated'
                )
                if table == 'agent_runs' and obj in db.dirty:
                    from sqlalchemy import inspect

                    if not inspect(obj).attrs.status.history.has_changes():
                        continue
                if obj in db.deleted:
                    state = 'deleted'
                if (
                    state == 'failed'
                    and table == 'agent_tool_executions'
                    and data.get('error_code') in ('FORBIDDEN', 'NOT_FOUND')
                ):
                    state = 'denied'
                from .log_business import capture

                extras = capture(obj, data, table)
                if (
                    table == 'operation_audits'
                    and data.get('resource_type') == 'controller'
                    and state == 'succeeded'
                ):
                    state = (
                        'submitted'
                        if (data.get('request_payload') or {}).get('changed_fields')
                        else 'unchanged'
                    )
                if table == 'instances' and state == 'idle':
                    state = data.get('creation_status') or 'updated'
                if table == 'personal_model_current' and obj in db.dirty:
                    from sqlalchemy import inspect

                    if not inspect(obj).attrs.version_id.history.has_changes():
                        continue
                rid = (
                    data.get('resource_id')
                    if table == 'operation_audits'
                    else data.get('version_id')
                    if table == 'personal_model_current'
                    else data.get('id')
                )
                db.info.setdefault('events', []).append(
                    (
                        MODULES[table],
                        table,
                        state,
                        dict(
                            **extras,
                            duration_ms=data.get('duration_ms'),
                            resource_type=data.get('resource_type') or table,
                            resource_id=rid or data.get('instance_id'),
                            actor_user_id=data.get('actor_user_id') or context.get().get('actor_user_id'),
                            target_user_id=rid
                            if table == 'users'
                            else data.get('target_user_id')
                            or data.get('user_id')
                            or data.get('owner_user_id'),
                            namespace=data.get('namespace_snapshot') or data.get('namespace_name'),
                            reason=data.get('action_type') or data.get('step') or data.get('approval_status'),
                            run_id=rid
                            if table == 'agent_runs'
                            else data.get('run_id') or context.get().get('run_id'),
                            operation_id=data.get('operation_id') or data.get('active_operation_id'),
                            conversation_id=data.get('conversation_id'),
                            trace_id=data.get('trace_id'),
                            tool_call_id=data.get('tool_call_id'),
                            tool=data.get('tool_name'),
                            code=data.get('error_code')
                            or data.get('failure_code')
                            or data.get('operation_error_code'),
                            cause_event_id=data.get('failure_event_id'),
                        ),
                    )
                )
        except Exception:
            logger.warning('State observation unavailable')

    @event.listens_for(factory, 'after_transaction_create')
    def savepoint(db, transaction):
        if transaction.nested:
            db.info.setdefault('event_offsets', []).append(len(db.info.get('events', ())))

    @event.listens_for(factory, 'after_commit')
    def committed(db):
        if db.in_nested_transaction():
            if db.info.get('event_offsets'):
                db.info['event_offsets'].pop()
            return
        db.info.pop('event_offsets', None)
        for module, stage, outcome, attrs in db.info.pop('events', []):
            emit_event(module, stage, outcome, **attrs)

    @event.listens_for(factory, 'after_rollback')
    def rollback(db):
        if db.in_nested_transaction() and db.info.get('event_offsets'):
            index = db.info['event_offsets'].pop()
            if 'events' in db.info:
                del db.info['events'][index:]
            return
        db.info.pop('event_offsets', None)
        db.info.pop('events', None)


def observe(module, dependency=None, *, success='succeeded', failures_only=False):
    """Capture operation boundaries without serializing arguments or return values."""
    from functools import wraps
    import inspect

    def decorate(fn):
        stage = fn.__name__
        signature = inspect.signature(fn)

        @contextmanager
        def span(args, kwargs):
            ids = {}
            try:
                arguments = signature.bind_partial(*args, **kwargs).arguments
                for key in ('operation_id', 'run_id', 'namespace', 'conversation_id', 'tool_call_id'):
                    if key in arguments and type(arguments[key]) in (str, int):
                        ids[key] = arguments[key]
                for key in ('instance', 'task', 'operation', 'version', 'job', 'lease', 'row', 'run', 'user'):
                    obj = arguments.get(key)
                    if not obj or not hasattr(obj, '__dict__'):
                        continue
                    data = vars(obj)
                    if key == 'user':
                        ids['target_user_id'] = data.get('id')
                    elif key == 'run':
                        ids['run_id'] = data.get('id')
                    else:
                        ids.update(resource_type=key, resource_id=data.get('id'))
                    if data.get('operation_id'):
                        ids['operation_id'] = data['operation_id']
            except Exception:
                pass
            stamp = time.monotonic()
            correlation = context.get().get('correlation_id') or ids.get('run_id') or uid()
            with bind(correlation_id=correlation, **ids):
                if not failures_only:
                    emit_event(module, stage, 'started', dependency=dependency)
                try:
                    yield
                except BaseException as exc:
                    status = getattr(exc, 'status_code', None)
                    outcome = (
                        'cancelled'
                        if isinstance(exc, (asyncio.CancelledError, GeneratorExit))
                        else 'denied'
                        if isinstance(exc, PermissionError)
                        or (dependency is None and status in (400, 403, 404, 409, 422))
                        else 'failed'
                    )
                    cause = origin(exc)
                    eid = emit_event(
                        module,
                        stage,
                        outcome,
                        dependency=dependency,
                        error=exc,
                        cause_event_id=cause and cause[1],
                        duration_ms=int((time.monotonic() - stamp) * 1000),
                    )
                    if not cause and eid:
                        try:
                            exc._mini_failure = (None, eid)
                        except Exception:
                            pass
                    raise
                if not failures_only:
                    emit_event(
                        module,
                        stage,
                        success,
                        dependency=dependency,
                        duration_ms=int((time.monotonic() - stamp) * 1000),
                    )

        @wraps(fn)
        def sync(*args, **kwargs):
            with span(args, kwargs):
                return fn(*args, **kwargs)

        @wraps(fn)
        async def asynchronous(*args, **kwargs):
            with span(args, kwargs):
                return await fn(*args, **kwargs)

        return asynchronous if inspect.iscoroutinefunction(fn) else sync

    return decorate
