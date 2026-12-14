from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update

from app.core.config import settings
from app.db.session import SessionLocal
from app.models.knowledge import KnowledgeJob as Job, KnowledgeVersion as Version, KnowledgeDocument as Document, utcnow
from .document_service import TERMINAL
from .errors import LeaseLost, IngestionError


@dataclass(frozen=True)
class Lease:
    id: int
    owner: str


def release(job):
    job.lease_owner = job.lease_until = None


def failure(db, job, error):
    job.error_code, job.error_message = error.code, str(error)
    job.steps = {**job.steps, job.current_step: 'failed'}
    release(job)
    if error.retryable and job.attempt_count < job.max_attempts:
        job.status = 'queued'
        job.next_attempt_at = utcnow() + timedelta(seconds=min(300, 5 * 2**(job.attempt_count-1)))
        return
    job.status = 'failed'
    job.finished_at = utcnow()
    if job.job_type in ('restore','prune'):
        db.get(Document, job.document_id).status = 'failed'
    if job.job_type == 'ingest':
        version = db.get(Version, job.version_id)
        version.status = 'failed'
        version.error_code, version.error_message = error.code, str(error)
        db.get(Document, job.document_id).status = 'failed'


def claim():
    now = utcnow()
    with SessionLocal.begin() as db:
        eligible = or_((Job.status == 'queued') & (Job.next_attempt_at <= now),
                       (Job.status.not_in(TERMINAL)) & (Job.lease_until <= now))
        job = db.scalar(select(Job).where(eligible).order_by(Job.id).limit(1).with_for_update(skip_locked=True))
        if not job:
            return None
        if job.attempt_count >= job.max_attempts:
            failure(db, job, IngestionError('lease_expired', '处理多次中断，请检查 Worker 资源后重试'))
            return None
        job.attempt_count += 1
        job.started_at = job.started_at or now
        job.attempt_started_at = now
        job.status = job.current_step = 'validating' if job.job_type in ('ingest','restore') else 'cleaning'
        job.steps = {k: 'running' if k == job.status else 'pending' for k in job.steps}
        job.progress_percent = 3
        job.error_message = job.error_code = None
        job.lease_owner = uuid4().hex
        job.heartbeat_at = now
        job.lease_until = now + timedelta(seconds=settings.knowledge_lease_seconds)
        return Lease(job.id, job.lease_owner)


def ownership(lease):
    return (Job.id == lease.id, Job.lease_owner == lease.owner, Job.lease_until > utcnow(),
            Job.attempt_started_at > utcnow()-timedelta(seconds=settings.knowledge_job_timeout_seconds))


def heartbeat(lease):
    with SessionLocal.begin() as db:
        now = utcnow()
        return db.execute(update(Job).where(*ownership(lease)).values(
            heartbeat_at=now, lease_until=now + timedelta(seconds=settings.knowledge_lease_seconds))).rowcount == 1


def reconcile_switch(store):
    """Repair interrupted Qdrant writes using the committed document pointer."""
    now = utcnow()
    with SessionLocal.begin() as db:
        job = db.scalar(select(Job).where(Job.sync_pending.is_(True), Job.next_attempt_at <= now,
                        or_(Job.lease_until.is_(None), Job.lease_until <= now))
                        .limit(1).with_for_update(skip_locked=True))
        if not job:
            return
        doc = db.scalar(select(Document).where(Document.id == job.document_id).with_for_update())
        try:
            if not doc.deleted_at:
                store.require_identity(db)
                if doc.current_version_id:
                    store.mark(doc.current_version_id, True)
                for version_id in {job.version_id, job.previous_version_id} - {None, doc.current_version_id}:
                    store.mark(version_id, False)
            job.sync_pending = False
        except IngestionError:
            if job.status in TERMINAL:
                job.next_attempt_at = now + timedelta(seconds=60)


@contextmanager
def transaction(lease):
    with SessionLocal.begin() as db:
        job = db.scalar(select(Job).where(*ownership(lease)).with_for_update())
        if not job:
            raise LeaseLost
        yield db, job
        if job.lease_owner and job.lease_until <= utcnow():
            raise LeaseLost


def advance(job, step, progress):
    steps = dict(job.steps)
    for key, value in steps.items():
        if key == step:
            steps[key] = 'running'
        elif value == 'running':
            steps[key] = 'succeeded'
    if step == 'cleaning' and steps.get('ocr') == 'pending':
        steps['ocr'] = 'skipped'
    job.steps = steps
    job.current_step = job.status = step
    job.progress_percent = progress


def succeed(job):
    advance(job, 'succeeded', 100)
    job.finished_at = utcnow()
    release(job)
