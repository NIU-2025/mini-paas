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
        if hasattr(Event, k) and v:
            terms.append(getattr(Event, k) == v)
    if f.keyword:
        terms.append(
            or_(
                *(
                    col.contains(f.keyword, autoescape=True)
                    for col in (
                        Event.message,
                        Event.error_code,
                        Event.module,
                        Event.stage_code,
                        Event.resource_id,
                    )
                )
            )
        )
    return terms


def page(db, q, index, size):
    return dict(
        total=db.scalar(select(func.count()).select_from(q.order_by(None).subquery())),
        page=index,
        page_size=size,
        items=[dto(row) for row in db.scalars(q.offset((index - 1) * size).limit(size))],
    )


@router.get('/events')
def events(f: Filters = Depends(), db=DB):
    result = page(
        db,
        select(Event).where(*conditions(f)).order_by(Event.occurred_at.desc(), Event.id.desc()),
        f.page,
        f.page_size,
    )
    return dict(**result, time_from=f.time_from, time_to=f.time_to)


@router.get('/correlations')
def correlations(f: Filters = Depends(), db=DB):
    result = page(
        db,
        select(Event).where(*conditions(f, True)).order_by(Event.occurred_at, Event.id),
        f.page,
        f.page_size,
    )
    return dict(**result, time_from=f.time_from, time_to=f.time_to)


@router.get('/overview')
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
        total=sum(levels.values()),
        levels=levels,
        modules=counts(Event.module),
        errors=counts(Event.error_code, True),
        top_errors=[dict(error_code=k, count=n) for k, n in db.execute(top)],
        incidents=db.scalar(select(func.count()).select_from(Incident).where(Incident.status == 'pending')),
        active=[dto(a) for a in db.scalars(active.order_by(Alert.last_at.desc()).limit(10))],
        firing=db.scalar(select(func.count()).select_from(Alert).where(Alert.status == 'firing')),
        queue_depth=logs.pending.qsize(),
        dropped=logs.dropped,
        last_write=logs.last_write,
        latest=[
            dto(e)
            for e in db.scalars(
                select(Event)
                .where(*terms, Event.level.in_(['ERROR', 'CRITICAL']))
                .order_by(Event.occurred_at.desc())
                .limit(10)
            )
        ],
    )


@router.get('/events/{key}')
def detail(key: str, db=DB):
    row = get(db, Event, key)
    diagnostic = None
    if row.error_code:
        diagnostic = logs.diagnostic_view(
            row.stage_code, row.error_code, row.dependency, row.http_status, row.exception_type
        )
        diagnostic['event_id'] = row.id
    return dict(**dto(row), diagnostic=diagnostic)


@router.get('/incidents')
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
def incident(key: str, db=DB):
    row = get(db, Incident, key)
    return dict(
        **dto(row),
        affected_users=db.scalar(
            select(func.count(func.distinct(Event.actor_user_id))).where(Event.incident_id == key)
        ),
        events=[
            dto(e)
            for e in db.scalars(
                select(Event).where(Event.incident_id == key).order_by(Event.occurred_at.desc()).limit(30)
            )
        ],
        actions=[
            dto(a)
            for a in db.scalars(
                select(Action).where(Action.incident_id == key).order_by(Action.created_at.desc()).limit(50)
            )
        ],
    )


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_version: int = Field(ge=1)
    status: Literal['processing', 'resolved', 'ignored', 'pending']
    note: str = Field('', max_length=256)


@router.patch('/incidents/{key}')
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
        item['evaluation_state'] = evaluation(rule, probe)
    return result


def evaluation(rule, probe=None):
    if not rule or not rule.enabled or not logs.settings.system_alerts_enabled:
        return 'disabled'
    if not rule.evaluated_at:
        return 'unknown'
    if now() - rule.evaluated_at > timedelta(minutes=3):
        return 'stale'
    if rule.evaluation_state != 'checked':
        return rule.evaluation_state
    return probe.state if probe else rule.evaluation_state


@router.get('/alerts/{key}')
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
        dto(alert),
        event_id=ref.id if ref else None,
        check=dto(probe) if probe else None,
        evaluation_state=evaluation(db.get(Rule, alert.rule_id), probe),
    )


@router.get('/alert-rules')
def rules(db=DB):
    try:
        seed(db)
        db.commit()
    except IntegrityError:
        db.rollback()
    checks = {}
    for row in db.scalars(select(Probe).order_by(Probe.checked_at.desc()).limit(500)):
        checks.setdefault(row.rule_id, []).append(dto(row))
    return dict(
        items=[
            dict(dto(r), evaluation_state=evaluation(r), checks=checks.get(r.id, []))
            for r in db.scalars(select(Rule).order_by(Rule.id))
        ]
    )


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
        check.since = None
        check.state = row.evaluation_state
    db.commit()
    logs.emit_event('alerts', 'rule_change', 'succeeded', actor_user_id=user.id, rule_id=key)
    return dto(row)


@router.get('/notifications')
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
def read_notice(key: str, user=Depends(require_admin), db=DB):
    get(db, Notice, key)
    db.merge(Receipt(user_id=user.id, notice_id=key))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
    return dict(read=True)


@router.post('/notifications/read-all')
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
