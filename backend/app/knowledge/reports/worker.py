"""Report and snapshot queue. Only ingestion workers perform OCR and vector writes."""
from app.services.system_logs import observe as observe_event
import logging
import time
from datetime import timedelta
from threading import Thread, Event
from uuid import uuid4

from sqlalchemy import or_, select, update

from app.core.config import settings as cfg
from app.db.session import SessionLocal
from app.models.knowledge import ReportRun as Run, KnowledgeDocument, KnowledgeJob, DailySnapshot, utcnow
from ..job_queue import Lease, release
from ..errors import LeaseLost
from ..storage import save_generated_markdown
from . import aggregation, collectors, renderer, service
from .periods import local

log = logging.getLogger('report_worker')
ACTIVE = ('collecting','generating','rendering')
TIME = timedelta(seconds=cfg.knowledge_report_lease_seconds)


def terminal(run, state, error=None):
    run.status = state
    run.finished_at = utcnow()
    run.error_message = error
    release(run)


def claim():
    now = utcnow()
    with SessionLocal.begin() as db:
        run = db.scalar(select(Run).where(or_(
            (Run.status.in_(('queued','waiting_snapshot','ingesting'))) & (Run.next_attempt_at <= now),
            Run.status.in_(ACTIVE) & (Run.lease_until <= now)))
            .order_by(Run.next_attempt_at, Run.id).limit(1).with_for_update(skip_locked=True))
        if not run:
            return None
        if run.status == 'ingesting':
            job = db.get(KnowledgeJob, run.ingestion_job_id)
            doc = db.get(KnowledgeDocument, run.document_id)
            if not doc or doc.deleted_at:
                terminal(run, 'cancelled', '文档已删除')
            elif job and job.status=='succeeded' and doc.current_version_id==run.version_id:
                terminal(run, 'succeeded')
            elif not job or job.status in ('cancelled','failed','succeeded'):
                run.error_code = 'ingesting'
                terminal(run, 'failed', job.error_message if job and job.error_message else '入库版本未生效')
            else:
                run.next_attempt_at = now+timedelta(seconds=5)
            return False
        if run.report_type != 'snapshot' and not run.report_data:
            snapshot = db.scalar(select(Run.status).where(Run.scope_type==run.scope_type, Run.scope_id==run.scope_id,
                                 Run.period_end==run.period_end, Run.report_type=='snapshot'))
            if snapshot not in ('succeeded','failed','cancelled') and now < run.period_end + timedelta(
                    seconds=cfg.knowledge_report_snapshot_wait_seconds):
                run.status = 'waiting_snapshot'
                run.next_attempt_at = now+timedelta(seconds=45)
                return False
        if run.attempt_count >= run.max_attempts:
            run.error_code = run.status
            terminal(run, 'failed', '多次处理中断，请检查资源后重试')
            return False
        run.status = 'collecting'
        run.started_at = now
        run.error_code = run.error_message = None
        run.attempt_count += 1
        run.lease_owner = uuid4().hex
        run.heartbeat_at, run.lease_until = now, now+TIME
        return Lease(run.id, run.lease_owner)


def owned(lease):
    return (Run.id==lease.id, Run.lease_owner==lease.owner, Run.lease_until > utcnow(), Run.status.in_(ACTIVE))


def locked(db, lease):
    run = db.scalar(select(Run).where(*owned(lease)).with_for_update())
    if not run:
        raise LeaseLost
    return run


def heartbeat(lease, stop):
    while not stop.wait(TIME.total_seconds()/3):
        try:
            with SessionLocal.begin() as db:
                now = utcnow()
                if not db.execute(update(Run).where(*owned(lease), Run.started_at >
                        now-timedelta(seconds=cfg.knowledge_job_timeout_seconds)).values(
                        heartbeat_at=now, lease_until=now+TIME)).rowcount:
                    return
        except Exception:
            log.warning('Heartbeat failed task=%s', lease.id)


@observe_event('report', None, success='completed')
def process(lease):
    with SessionLocal() as db:
        run = locked(db, lease)
        db.expunge(run)
    if run.report_type == 'snapshot':
        with SessionLocal() as db:
            data, quality = collectors.collect(db, run)
        with SessionLocal.begin() as db:
            task = locked(db, lease)
            db.add(DailySnapshot(scope_type=task.scope_type, scope_id=task.scope_id,
                snapshot_date=local(task.period_start), period_start=task.period_start, period_end=task.period_end,
                status=quality['status'], metrics_data=data, data_quality=quality, schema_version=1, collected_at=utcnow()))
            terminal(task, 'succeeded')
        return
    with SessionLocal() as db:
        data = run.report_data or aggregation.build(db, run)
    if 'generation' not in data:
        with SessionLocal.begin() as db:
            task = locked(db, lease)
            task.report_data = data
            task.status = 'generating'
        generation = renderer.analyse(data)
        log.warning('report_generate task=%s status=%s ms=%s tokens=%s', run.id, generation['status'],
                    generation['duration_ms'], generation['usage'])
        data = {**data, 'generation':generation}
    with SessionLocal.begin() as db:
        task = locked(db, lease)
        task.prompt_version = data['generation'].get('prompt_version')
        task.model_name = data['generation'].get('model')
        task.report_data = data
        task.status = 'rendering'
    with SessionLocal.begin() as db:
        from ..platform_index import control
        task = locked(db, lease)
        if control(db).frozen:
            task.status = 'queued'
            task.attempt_count -= 1
            task.next_attempt_at = utcnow() + timedelta(seconds=20)
            release(task)
            return
        stored = save_generated_markdown(renderer.title(data), renderer.markdown(data))
        service.publish(db, task, stored)
        release(task)


def consume():
    while True:
        try:
            if not cfg.knowledge_report_enabled:
                time.sleep(30)
                continue
            lease = claim()
            if lease is None:
                time.sleep(3)
            if not lease:
                continue
            stop = Event()
            thread = Thread(target=heartbeat, args=(lease, stop), daemon=True)
            thread.start()
            try:
                process(lease)
            except LeaseLost:
                pass
            except Exception as exc:
                log.warning('Report task=%s error=%s', lease.id, type(exc).__name__)
                with SessionLocal.begin() as db:
                    run = locked(db, lease)
                    run.error_code = run.status
                    run.error_message = '报告处理失败，请检查数据源、数据库和文档卷'
                    if run.attempt_count >= run.max_attempts:
                        terminal(run, 'failed', run.error_message)
                    else:
                        run.status = 'queued'
                        run.next_attempt_at = utcnow()+timedelta(seconds=5*2**(run.attempt_count-1))
                        release(run)
            finally:
                stop.set()
                thread.join(1)
        except Exception as exc:
            log.warning('Report queue unavailable (%s)', type(exc).__name__)
            time.sleep(5)


if __name__ == '__main__':
    for _ in range(cfg.knowledge_report_worker_concurrency-1):
        Thread(target=consume, daemon=True).start()
    consume()
