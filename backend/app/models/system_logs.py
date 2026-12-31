from datetime import datetime, timezone
from uuid import uuid4
import sqlalchemy as sa
from sqlalchemy.orm import mapped_column as col
from app.db.base import Base
from sqlalchemy.dialects.mysql import DATETIME

PreciseTime = sa.DateTime().with_variant(DATETIME(fsp=6), 'mysql')


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def uid():
    return str(uuid4())


class Record:
    id = col(sa.String(64), primary_key=True, default=uid)
    created_at = col(PreciseTime, default=now, nullable=False, index=True)


class Event(Record, Base):
    __tablename__ = 'system_log_events'
    __table_args__ = (
        sa.Index('ix_log_time', 'occurred_at', 'id'),
        sa.Index('ix_log_module', 'module', 'level', 'occurred_at'),
        sa.Index('ix_log_resource', 'resource_type', 'resource_id', 'occurred_at'),
        sa.Index('ix_log_code', 'error_code', 'occurred_at'),
    )
    category = col(sa.String(16),index=True)
    semantic_code = col(sa.String(96),index=True)
    actor_name = col(sa.String(128),index=True)
    resource_name = col(sa.String(255),index=True)
    business = col(sa.JSON)
    occurred_at = col(PreciseTime, nullable=False)
    schema_version = col(sa.Integer, default=1)
    module = col(sa.String(48))
    level = col(sa.String(12), index=True)
    event_code = col(sa.String(96), index=True)
    stage_code = col(sa.String(96))
    outcome = col(sa.String(40))
    message = col(sa.String(512))
    attributes = col(sa.JSON)
    duration_ms = col(sa.BigInteger)
    http_status = col(sa.Integer)
    actor_user_id = col(sa.BigInteger, index=True)
    target_user_id = col(sa.BigInteger, index=True)
    error_code = col(sa.String(128), index=True)
    exception_type = col(sa.String(128), index=True)
    dependency = col(sa.String(128), index=True)
    http_request_id = col(sa.String(128), index=True)
    correlation_id = col(sa.String(128), index=True)
    run_id = col(sa.String(128), index=True)
    conversation_id = col(sa.String(128), index=True)
    operation_id = col(sa.String(128), index=True)
    step_id = col(sa.String(128), index=True)
    tool_call_id = col(sa.String(128), index=True)
    trace_id = col(sa.String(128), index=True)
    observation_id = col(sa.String(128), index=True)
    provider_request_id = col(sa.String(128), index=True)
    resource_type = col(sa.String(128), index=True)
    resource_id = col(sa.String(128), index=True)
    namespace = col(sa.String(128), index=True)
    pod_uid = col(sa.String(128), index=True)
    job_uid = col(sa.String(128), index=True)
    cause_event_id = col(sa.String(128), index=True)
    fingerprint = col(sa.String(128), index=True)
    incident_id = col(sa.String(128), index=True)


class Incident(Record, Base):
    __tablename__ = 'system_incidents'
    active_key = col(sa.String(64), unique=True)
    fingerprint = col(sa.String(64), index=True)
    module = col(sa.String(48))
    error_code = col(sa.String(128))
    exception_type = col(sa.String(128))
    dependency = col(sa.String(128))
    first_at = col(PreciseTime)
    last_at = col(PreciseTime, index=True)
    resolved_at = col(PreciseTime, index=True)
    last_event_id = col(sa.String(64))
    count = col(sa.BigInteger, default=1)
    status = col(sa.String(20), default='pending', index=True)
    version = col(sa.Integer, default=1)


class Action(Record, Base):
    __tablename__ = 'system_incident_actions'
    incident_id = col(sa.String(64), index=True)
    actor_user_id = col(sa.BigInteger)
    before = col(sa.String(24))
    after = col(sa.String(24))
    note = col(sa.String(256))


class Rule(Record, Base):
    __tablename__ = 'system_alert_rules'
    name = col(sa.String(80))
    enabled = col(sa.Boolean, default=True)
    level = col(sa.String(12))
    threshold = col(sa.Float)
    window_minutes = col(sa.Integer)
    min_samples = col(sa.Integer)
    consecutive = col(sa.Integer)
    version = col(sa.Integer, default=1)

    evaluated_at = col(PreciseTime)
    evaluation_state = col(sa.String(24))
    changed_at = col(PreciseTime)


class Probe(Record, Base):
    measurement = col(sa.JSON)
    __tablename__ = 'system_alert_checks'
    rule_id = col(sa.String(64), index=True)
    scope_key = col(sa.String(160))
    checked_at = col(PreciseTime)
    state = col(sa.String(24))
    streak = col(sa.Integer, default=0)
    healthy_streak = col(sa.Integer, default=0)
    source_at = col(PreciseTime)
    source_id = col(sa.String(128))
    terminal_failures = col(sa.Integer, default=0)
    value = col(sa.Float)
    since = col(PreciseTime)
    evidence = col(sa.String(128))


class Alert(Record, Base):
    trigger_details = col(sa.JSON)
    latest_details = col(sa.JSON)
    __tablename__ = 'system_alerts'
    rule_id = col(sa.String(64), index=True)
    scope_key = col(sa.String(160))
    active_key = col(sa.String(64), unique=True)
    level = col(sa.String(12))
    status = col(sa.String(20), index=True)
    last_at = col(PreciseTime)
    recovered_at = col(PreciseTime)
    fired_value = col(sa.Float)
    fired_evidence = col(sa.String(128))
    rule_snapshot = col(sa.JSON)
    value = col(sa.Float)
    threshold = col(sa.Float)
    evidence = col(sa.String(128))


class Notice(Record, Base):
    __tablename__ = 'system_notifications'
    __table_args__ = (sa.UniqueConstraint('alert_id', 'kind', name='uq_alert_notice_kind'),)
    alert_id = col(sa.String(64), index=True)
    kind = col(sa.String(24))
    message = col(sa.String(256))


class Receipt(Base):
    __tablename__ = 'system_notification_reads'
    notice_id = col(sa.String(64), primary_key=True)
    user_id = col(sa.BigInteger, primary_key=True)
    read_at = col(PreciseTime, default=now)


class Evaluation(Record,Base):
    __tablename__ = 'system_alert_evaluations'
    finished_at = col(PreciseTime)
    duration_ms = col(sa.Integer)
    state = col(sa.String(24))
    results = col(sa.JSON)
    expected = col(sa.Integer)


tables = [m.__table__ for m in (Event, Incident, Action, Rule, Probe, Alert, Notice, Receipt, Evaluation)]
