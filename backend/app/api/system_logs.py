from datetime import datetime, timedelta, timezone
from typing import Literal
import re
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from fastapi.routing import APIRoute
from app.api.auth_dependencies import require_admin
from app.db.dependencies import get_db
from app.models.system_logs import Event, Incident, Action, Rule, Alert, Notice, Receipt, Probe, now
from app.services import system_logs as logs
from app.services.system_alerts import seed


from app.services import log_business as business, log_status
from app.models import User, Instance
from sqlalchemy import cast, String, and_
from functools import wraps


def output(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        return business.utc_json(fn(*args, **kwargs))

    return wrapped


class LogRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request):
            try:
                return await original(request)
            except SQLAlchemyError:
                raise HTTPException(503, '日志存储暂不可用') from None

        return handler


router = APIRouter(prefix='/admin/logs', dependencies=[Depends(require_admin)], route_class=LogRoute)
DB = Depends(get_db)
ID_FIELDS = (
    'run_id',
    'correlation_id',
    'operation_id',
    'http_request_id',
    'trace_id',
    'step_id',
    'tool_call_id',
    'resource_id',
    'pod_uid',
    'job_uid',
    'conversation_id',
    'provider_request_id',
    'incident_id',
    'observation_id',
)


def dto(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name != 'active_key'}


def get(db, model, key, lock=False):
    row = db.get(model, key, with_for_update=lock)
    if row is None:
        raise HTTPException(404, '记录不存在或已过期')
    return row


class Filters(BaseModel):
    hours: int = Field(24, ge=1, le=2160)
    time_from: datetime | None = None
    time_to: datetime | None = None
    category: Literal['business', 'technical', 'system'] | None = None
    semantic_code: str | None = Field(None, max_length=96)
    username: str | None = Field(None, max_length=128)
    resource_name: str | None = Field(None, max_length=255)
    keyword: str | None = Field(None, max_length=80)
    page: int = Field(1, ge=1, le=10000)
    page_size: int = Field(20, ge=1, le=100)
    level: str | None = Field(None, max_length=128)
    module: str | None = Field(None, max_length=128)
    error_code: str | None = Field(None, max_length=128)
    event_code: str | None = Field(None, max_length=128)
    stage_code: str | None = Field(None, max_length=128)
    outcome: str | None = Field(None, max_length=128)
    dependency: str | None = Field(None, max_length=128)
    resource_type: str | None = Field(None, max_length=128)
    namespace: str | None = Field(None, max_length=128)
    fingerprint: str | None = Field(None, max_length=128)
    run_id: str | None = Field(None, max_length=128)
    correlation_id: str | None = Field(None, max_length=128)
    operation_id: str | None = Field(None, max_length=128)
    http_request_id: str | None = Field(None, max_length=128)
    trace_id: str | None = Field(None, max_length=128)
    step_id: str | None = Field(None, max_length=128)
    tool_call_id: str | None = Field(None, max_length=128)
    resource_id: str | None = Field(None, max_length=128)
    pod_uid: str | None = Field(None, max_length=128)
    job_uid: str | None = Field(None, max_length=128)
    conversation_id: str | None = Field(None, max_length=128)
    provider_request_id: str | None = Field(None, max_length=128)
    incident_id: str | None = Field(None, max_length=128)
    observation_id: str | None = Field(None, max_length=128)
    actor_user_id: int | None = Field(None, gt=0)
    target_user_id: int | None = Field(None, gt=0)


def utc(t):
    return t.astimezone(timezone.utc).replace(tzinfo=None) if t.tzinfo else t


def conditions(f, correlated=False):
    if correlated and not any(getattr(f, k) for k in ID_FIELDS):
        raise HTTPException(422, '关联事件需要精确业务标识')
    end = utc(f.time_to) if f.time_to else now()
    start = utc(f.time_from) if f.time_from else end - timedelta(hours=f.hours)
    if not timedelta(0) < end - start <= timedelta(days=90):
        raise HTTPException(422, '时间范围必须在 90 天内')
    f.time_from, f.time_to = start, end
    terms = [Event.occurred_at >= start, Event.occurred_at < end]
    for k, v in f.model_dump(exclude_none=True).items():
        if k in ('resource_name', 'category'):
            continue
        if k == 'module' and v == 'logs':
            terms.append(
                or_(
                    Event.module == 'logs',
                    and_(
                        Event.stage_code == 'request',
                        Event.attributes['route'].as_string().contains('/logs/'),
                    ),
                )
            )
            continue
        if hasattr(Event, k) and v:
            terms.append(getattr(Event, k) == v)
    if f.category:
        legacy = (
            Event.stage_code == 'request'
            if f.category == 'technical'
            else Event.module.in_(['alerts', 'monitoring', 'observability', 'jobs', 'system', 'namespace'])
            if f.category == 'system'
            else Event.module.not_in(['alerts', 'monitoring', 'observability', 'jobs', 'system', 'namespace'])
        )
        if f.category != 'technical':
            legacy = and_(legacy, Event.stage_code != 'request')
        terms.append(or_(Event.category == f.category, and_(Event.category.is_(None), legacy)))
    elif not correlated and not any(getattr(f, k) for k in ID_FIELDS) and not f.error_code:
        terms.append(
            or_(
                Event.level.in_(['WARNING', 'ERROR', 'CRITICAL']),
                Event.category.in_(['business', 'system']),
                and_(Event.category.is_(None), Event.stage_code != 'request'),
            )
        )
    if f.username:
        terms.append(
            or_(
                Event.actor_name.contains(f.username, autoescape=True),
                and_(
                    Event.actor_name.is_(None),
                    Event.actor_user_id.in_(
                        select(User.id).where(User.username.contains(f.username, autoescape=True))
                    ),
                ),
            )
        )
    if f.resource_name:
        terms.append(
            or_(
                Event.resource_name.contains(f.resource_name, autoescape=True),
                and_(
                    Event.resource_name.is_(None),
                    Event.resource_type.in_(['instance', 'instances']),
                    Event.resource_id.in_(
                        select(cast(Instance.id, String)).where(
                            Instance.name.contains(f.resource_name, autoescape=True)
                        )
                    ),
                ),
            )
        )
    if f.keyword:
        matches = [k for k, v in business.STAGES.items() if f.keyword in v]
        terms.append(
            or_(
                Event.stage_code.in_(matches),
                *(
                    col.contains(f.keyword, autoescape=True)
                    for col in (
                        Event.message,
                        Event.resource_name,
                        Event.actor_name,
                        Event.semantic_code,
                        Event.error_code,
                        Event.module,
                        Event.stage_code,
                        Event.resource_id,
                    )
                ),
            )
        )
    return terms


def page(db, q, index, size):
    rows = db.scalars(q.offset((index - 1) * size).limit(size)).all()
    items = business.present(db, rows) if rows and isinstance(rows[0], Event) else [dto(row) for row in rows]
    if rows and isinstance(rows[0], Incident):
        groups(db, items)
    return dict(
        total=db.scalar(select(func.count()).select_from(q.order_by(None).subquery())),
        page=index,
        page_size=size,
        items=items,
    )


@router.get('/events')
@output
def events(f: Filters = Depends(), db=DB):
    result = page(
        db,
        select(Event).where(*conditions(f)).order_by(Event.occurred_at.desc(), Event.id.desc()),
        f.page,
        f.page_size,
    )
    return dict(**result, time_from=f.time_from, time_to=f.time_to)


@router.get('/correlations')
@output
def correlations(f: Filters = Depends(), db=DB):
    result = page(
        db,
        select(Event).where(*conditions(f, True)).order_by(Event.occurred_at, Event.id),
        f.page,
        f.page_size,
    )
    return dict(**result, time_from=f.time_from, time_to=f.time_to)


def groups(db, items):
    ids = [r['id'] for r in items]
    affected = dict(
        db.execute(
            select(Event.incident_id, func.count(func.distinct(Event.target_user_id)))
            .where(Event.incident_id.in_(ids))
            .group_by(Event.incident_id)
        ).all()
    )
    latest = {
        e['id']: e
        for e in business.present(
            db, db.scalars(select(Event).where(Event.id.in_([r['last_event_id'] for r in items])))
        )
    }
    for r in items:
        e = latest.get(r['last_event_id'], {})
        r.update(
            affected_users=affected.get(r['id']) or None,
            module_label=business.MODULES.get(r['module'], '平台服务'),
            description=e.get('description', '历史异常'),
            resource_name=e.get('resource_name'),
        )


@router.get('/detector')
@output
def detector():
    return log_status.cluster()


@router.get('/overview')
@output
def overview(f: Filters = Depends(), db=DB):
    terms = conditions(f)

    def counts(column, errors=False):
        q = select(column, func.count()).where(*terms)
        if errors:
            q = q.where(Event.level.in_(['ERROR', 'CRITICAL']))
        return {
            k or 'unknown': v
            for k, v in db.execute(q.group_by(column).order_by(func.count().desc()).limit(30))
        }

    levels = counts(Event.level)
    active = select(Alert).where(Alert.status == 'firing')
    top = (
        select(Event.error_code, func.count().label('count'))
        .where(*terms, Event.level.in_(['ERROR', 'CRITICAL']), Event.error_code.is_not(None))
        .group_by(Event.error_code)
        .order_by(func.count().desc(), Event.error_code)
        .limit(10)
    )
    return dict(
        time_from=f.time_from,
        time_to=f.time_to,
        business_count=db.scalar(
            select(func.count())
            .select_from(Event)
            .where(*conditions(f.model_copy(update={'category': 'business'})))
        ),
        modules_available=business.MODULES,
        total=sum(levels.values()),
        levels=levels,
        modules=counts(Event.module),
        errors=counts(Event.error_code, True),
        top_errors=[dict(error_code=k, count=n) for k, n in db.execute(top)],
        incidents=db.scalar(select(func.count()).select_from(Incident).where(Incident.status == 'pending')),
        processing=db.scalar(
            select(func.count()).select_from(Incident).where(Incident.status == 'processing')
        ),
        service=log_status.service(db),
        active=[
            log_status.decorate(dto(a)) for a in db.scalars(active.order_by(Alert.last_at.desc()).limit(10))
        ],
        firing=db.scalar(select(func.count()).select_from(Alert).where(Alert.status == 'firing')),
        queue_depth=logs.pending.qsize(),
        dropped=logs.dropped,
        last_write=logs.last_write,
        latest=business.present(
            db,
            db.scalars(
                select(Event)
                .where(*terms, Event.level.in_(['ERROR', 'CRITICAL']))
                .order_by(Event.occurred_at.desc(), Event.id.desc())
                .limit(10)
            ),
        ),
    )


@router.get('/events/{key}')
@output
def detail(key: str, db=DB):
    row = get(db, Event, key)
    diagnostic = None
    if row.error_code or row.http_status in (401, 403):
        diagnostic = logs.diagnostic_view(
            row.stage_code, row.error_code, row.dependency, row.http_status, row.exception_type
        )
        diagnostic['event_id'] = row.id
    item = business.present(db, [row])[0]
    if row.run_id:
        from app.models.agent import AgentRun

        run = db.get(AgentRun, row.run_id)
        item['has_run'] = bool(run)
        if run:
            item['run_status'] = run.status
            item['run_health'] = run.health_status
    return dict(**item, diagnostic=diagnostic)


@router.get('/incidents')
@output
def incidents(
    status: str | None = None,
    module: str | None = None,
    error_code: str | None = None,
    fingerprint: str | None = None,
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    hours: int = Query(24, ge=1, le=2160),
    page_no: int = Query(1, alias='page', ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db=DB,
):
    f = Filters(time_from=time_from, time_to=time_to, hours=hours)
    recent = Incident.id.in_(select(Event.incident_id).where(*conditions(f)))
    if not time_from and not time_to and status in ('pending', 'processing', 'ignored'):
        recent = or_(recent, Incident.active_key.is_not(None))
    q = select(Incident).where(recent)
    for col, v in [
        (Incident.status, status),
        (Incident.module, module),
        (Incident.error_code, error_code),
        (Incident.fingerprint, fingerprint),
    ]:
        if v:
            q = q.where(col == v)
    return page(db, q.order_by(Incident.last_at.desc(), Incident.id), page_no, page_size)


@router.get('/incidents/{key}')
@output
def incident(key: str, db=DB):
    row = get(db, Incident, key)
    item = dto(row)
    groups(db, [item])
    item['events'] = business.present(
        db,
        db.scalars(
            select(Event)
            .where(Event.incident_id == key)
            .order_by(Event.occurred_at.desc(), Event.id)
            .limit(30)
        ),
    )
    actions = [
        dto(a)
        for a in db.scalars(
            select(Action).where(Action.incident_id == key).order_by(Action.created_at.desc()).limit(50)
        )
    ]
    if actions:
        names = dict(
            db.execute(
                select(User.id, User.username).where(User.id.in_([a['actor_user_id'] for a in actions]))
            ).all()
        )
        for a in actions:
            a['actor_name'] = names.get(a['actor_user_id'])
    item['actions'] = actions
    return item


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version: int = Field(ge=1)
    status: Literal['processing', 'resolved', 'ignored', 'pending']
    note: str = Field('', max_length=256)


@router.patch('/incidents/{key}')
@output
def update_incident(key: str, change: Change, user=Depends(require_admin), db=DB):
    row = get(db, Incident, key, True)
    if row.version != change.expected_version or not row.active_key:
        raise HTTPException(409, '记录已更新，请刷新')
    if re.search(r'(?i)key|token|secret|cookie|pass|sk-|eyJ|://|密码|密钥|[A-Za-z0-9_-]{24}', change.note):
        raise HTTPException(422, '备注不能包含敏感数据')
    db.add(
        Action(
            incident_id=key, actor_user_id=user.id, before=row.status, after=change.status, note=change.note
        )
    )
    row.status = change.status
    row.version += 1
    if row.status == 'resolved':
        row.active_key = None
        row.resolved_at = now()
    db.commit()
    logs.emit_event('incident', 'incident_change', 'succeeded', resource_id=key, actor_user_id=user.id)
    return dto(row)


@router.get('/alerts')
@output
def alerts(
    alert_id: str | None = None,
    status: str | None = None,
    rule_id: str | None = None,
    page_no: int = Query(1, alias='page', ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db=DB,
):
    q = select(Alert)
    if alert_id:
        q = q.where(Alert.id == alert_id)
    if status:
        q = q.where(Alert.status == status)
    if rule_id:
        q = q.where(Alert.rule_id == rule_id)
    result = page(db, q.order_by(Alert.created_at.desc(), Alert.id), page_no, page_size)
    policies = {r.id: r for r in db.scalars(select(Rule))}
    checks = {
        p.id: p
        for p in db.scalars(
            select(Probe).where(
                Probe.id.in_([logs.digest(a['rule_id'], a['scope_key']) for a in result['items']])
            )
        )
    }
    for item in result['items']:
        rule = policies.get(item['rule_id'])
        probe = checks.get(logs.digest(item['rule_id'], item['scope_key']))
        log_status.decorate(item)
        item['evaluation_state'] = log_status.state(rule, probe, item['status'] == 'firing')
    return result


@router.get('/alerts/{key}')
@output
def alert_detail(key: str, db=DB):
    alert = get(db, Alert, key)
    probe = db.get(Probe, logs.digest(alert.rule_id, alert.scope_key))
    ref = db.get(Event, alert.fired_evidence) if alert.fired_evidence else None
    if not ref and alert.rule_id in ('agent', 'llm', 'reranker'):
        col = Event.run_id if alert.rule_id == 'agent' else Event.resource_id
        ref = db.scalar(
            select(Event).where(col == alert.fired_evidence).order_by(Event.occurred_at.desc()).limit(1)
        )
    return dict(
        log_status.decorate(dto(alert)),
        incident_id=ref.incident_id if ref else None,
        run_id=ref.run_id if ref else None,
        event_id=ref.id if ref else None,
        check=dto(probe) if probe else None,
        evaluation_state=log_status.state(db.get(Rule, alert.rule_id), probe, alert.status == 'firing'),
    )


@router.get('/alert-rules')
@output
def rules(db=DB):
    try:
        seed(db)
        db.commit()
    except IntegrityError:
        db.rollback()
    return log_status.rule_list(db)


class RulePatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version: int = Field(ge=1)
    enabled: bool | None = None
    level: Literal['WARNING', 'CRITICAL'] | None = None
    threshold: float | None = Field(None, gt=0, le=100)
    window_minutes: int | None = Field(None, ge=1, le=1440)
    min_samples: int | None = Field(None, ge=1, le=10000)
    consecutive: int | None = Field(None, ge=1, le=100)


@router.patch('/alert-rules/{key}')
@output
def change_rule(key: str, change: RulePatch, user=Depends(require_admin), db=DB):
    row = get(db, Rule, key, True)
    if row.version != change.expected_version:
        raise HTTPException(409, '规则已更新，请刷新')
    allowed = {'level', 'enabled'}
    if key in ('agent', 'reranker', 'disk'):
        allowed.update(('threshold', 'window_minutes'))
    if key in ('agent', 'reranker'):
        allowed.add('min_samples')
    if key not in ('agent', 'reranker', 'disk', 'compensation', 'pod'):
        allowed.add('consecutive')
    if key in ('pod', 'llm'):
        allowed.add('window_minutes')
    for field, value in change.model_dump(exclude_none=True, exclude={'expected_version'}).items():
        if field not in allowed:
            raise HTTPException(422, '该规则不支持此参数')
        setattr(row, field, value)
    row.version += 1
    row.changed_at = now()
    row.evaluation_state = 'pending' if row.enabled else 'disabled'
    for check in db.scalars(select(Probe).where(Probe.rule_id == key)):
        check.streak = check.healthy_streak = check.terminal_failures = 0
        check.since = check.value = check.measurement = None
        check.state = row.evaluation_state
    db.commit()
    logs.emit_event('alerts', 'rule_change', 'succeeded', actor_user_id=user.id, rule_id=key)
    return dto(row)


@router.get('/notifications')
@output
def notices(
    user=Depends(require_admin),
    db=DB,
    read: bool | None = None,
    page_no: int = Query(1, alias='page', ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=100),
):
    seen = select(Receipt.notice_id).where(Receipt.user_id == user.id)
    watermark = now()
    q = select(Notice, Notice.id.in_(seen)).where(Notice.created_at <= watermark)
    if read is not None:
        q = q.where(Notice.id.in_(seen) if read else Notice.id.not_in(seen))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    q = q.order_by(Notice.created_at.desc(), Notice.id).offset((page_no - 1) * page_size).limit(page_size)
    return dict(
        watermark=watermark,
        total=total,
        items=[dict(**dto(n), read=flag) for n, flag in db.execute(q)],
        unread=db.scalar(select(func.count()).select_from(Notice).where(Notice.id.not_in(seen))),
    )


@router.post('/notifications/{key}/read')
@output
def read_notice(key: str, user=Depends(require_admin), db=DB):
    get(db, Notice, key)
    db.merge(Receipt(user_id=user.id, notice_id=key))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
    return dict(read=True)


@router.post('/notifications/read-all')
@output
def read_all(until: datetime, user=Depends(require_admin), db=DB):
    watermark = min(utc(until), now())
    seen = select(Receipt.notice_id).where(Receipt.user_id == user.id)
    for _ in range(3):
        ids = db.scalars(
            select(Notice.id).where(Notice.created_at <= watermark, Notice.id.not_in(seen))
        ).all()
        try:
            db.add_all(Receipt(notice_id=i, user_id=user.id) for i in ids)
            db.commit()
            return dict(read=True, until=watermark)
        except IntegrityError:
            db.rollback()
    raise HTTPException(409, '通知状态已更新，请刷新')
