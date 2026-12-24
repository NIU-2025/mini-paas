from dataclasses import asdict
from datetime import timedelta
import json

from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError

from app.core.config import settings as cfg
from app.models import User
from app.models.knowledge import KnowledgeDocument as Doc, KnowledgeVersion as Version, KnowledgeJob as Job
from app.models.knowledge import ReportRun as Run, KnowledgeAudit, utcnow
from ..document_service import create_job, fields, latest
from ..permission_service import visible, admin
from .periods import end_date, utc, local, today, USER_WEEK, PLATFORM_WEEK, MONTH
from .collectors import eligible
from .renderer import title


def enqueue(db, kind, start, dry_run=False, actor=None):
    stop = end_date(kind, start)
    if stop > today() or start.year < 2000:
        raise ValueError('仅允许已结束的自然周期')
    begin, end = utc(start), utc(stop)
    ids, created, skipped = [], 0, 0

    def submit(report_type, uid):
        nonlocal created
        where = dict(report_type=report_type, scope_type='user' if uid else 'platform', scope_id=uid,
                     period_start=begin, period_end=end)
        row = db.scalar(select(Run).filter_by(**where))
        if not row and not dry_run:
            try:
                with db.begin_nested():
                    row = Run(**where, timezone=cfg.knowledge_report_timezone, status='queued',
                              attempt_count=0, generation_attempt=1, max_attempts=cfg.knowledge_report_max_attempts)
                    db.add(row)
                    db.flush()
                    created += 1
            except IntegrityError:
                row = db.scalar(select(Run).filter_by(**where).with_for_update())
                if not row:
                    raise
        ids.append(row.id if row else None)

    submit(kind, 0)
    if kind in (PLATFORM_WEEK, 'snapshot'):
        users = eligible(db, begin, end)
        cursor = 0
        while True:
            batch = db.scalars(users.where(User.id > cursor).limit(cfg.knowledge_report_batch_size)).all()
            if not batch:
                break
            for uid in batch:
                submit(USER_WEEK if kind == PLATFORM_WEEK else kind, uid)
            cursor = batch[-1]
        skipped = db.scalar(select(func.count(User.id)).where(User.status=='active')) - len(ids)+1
    result = dict(ids=ids, created=created, skipped=skipped, dry_run=dry_run)
    if not dry_run:
        db.add(KnowledgeAudit(actor_id=actor, action='enqueue_'+kind, details=dict(
            period=str(start), created=created, skipped=skipped)))
    return result


def publish(db, run, stored):
    doc = db.scalar(select(Doc).where(Doc.report_run_id==run.id).with_for_update())
    if not doc:
        doc = Doc(title=title(run.report_data), report_run_id=run.id, source_type='report',
                  report_period_start=run.period_start, report_period_end=run.period_end, created_by=None,
                  document_type=run.report_type, visibility_scope=run.scope_type,
                  owner_user_id=run.scope_id or None, status='processing')
        db.add(doc)
        db.flush()
    elif doc.deleted_at or doc.status=='processing':
        raise ValueError('document unavailable')
    doc.status = 'processing'
    number = db.scalar(select(func.max(Version.version_number)).where(Version.document_id==doc.id)) or 0
    version = Version(**asdict(stored), document_id=doc.id, version_number=number+1, status='processing',
                      report_data=run.report_data)
    db.add(version)
    db.flush()
    job = create_job(db, doc, version)
    run.document_id, run.version_id, run.ingestion_job_id = doc.id, version.id, job.id
    run.status = 'ingesting'
    run.next_attempt_at = utcnow()+timedelta(seconds=3)


def info(run):
    result = fields(run, 'id report_type scope_type scope_id status document_id version_id ingestion_job_id '
                         'generation_attempt attempt_count started_at finished_at created_at error_code error_message')
    return dict(**result, period_start=local(run.period_start), period_end=local(run.period_end),
                quality=(run.report_data or {}).get('quality'),
                analysis_status=(run.report_data or {}).get('generation',{}).get('status'))


def restart(db, actor, run_id, regenerate, expected):
    from ..platform_index import permit_write
    permit_write(db)
    run = db.scalar(select(Run).where(Run.id==run_id).with_for_update())
    if not run or run.report_type=='snapshot' and regenerate:
        raise HTTPException(404, '报告不存在')
    if run.generation_attempt != expected or run.status not in (['failed','succeeded'] if regenerate else ['failed']):
        raise HTTPException(409, '任务状态已变化，请刷新')
    doc = db.scalar(select(Doc).where(Doc.id==run.document_id).with_for_update()) if run.document_id else None
    if doc and (doc.deleted_at or doc.status=='processing'):
        raise HTTPException(409, '报告已删除或正在处理')
    if run.ingestion_job_id and not regenerate:
        version = db.get(Version, run.version_id)
        if latest(db, doc.id).id != run.ingestion_job_id or version.status != 'failed':
            raise HTTPException(409, '版本状态已变化，请重新生成')
        version.status = doc.status = 'processing'
        version.error_code = version.error_message = None
        run.ingestion_job_id = create_job(db, doc, version, actor_id=actor).id
        run.status = 'ingesting'
    else:
        if regenerate:
            run.generation_attempt += 1
            run.report_data = run.ingestion_job_id = run.version_id = run.prompt_version = run.model_name = None
        run.status = 'queued'
    run.next_attempt_at, run.attempt_count = utcnow(), 0
    run.error_code = run.error_message = run.finished_at = run.started_at = None
    db.add(KnowledgeAudit(actor_id=actor, action='regenerate' if regenerate else 'retry', report_run_id=run.id))
    db.flush()
    return info(run)


def metrics_for(db, user, args):
    start, end = args.bounds()
    uid = (getattr(args,'target_user_id',None) or user.id) if args.report_type==USER_WEEK else 0
    if (uid != user.id and not admin(user)) or (uid and not db.get(User, uid)):
        raise PermissionError
    run = db.scalar(select(Run).where(Run.report_type==args.report_type, Run.scope_id==uid,
                    Run.period_start==utc(start), Run.period_end==utc(end)))
    empty = {'status':'no_data', 'hits':[], 'warnings':[]}
    if not run:
        return empty
    found = db.execute(visible(user).where(Doc.report_run_id==run.id, Doc.id==run.document_id,
        Doc.report_period_start==utc(start), Doc.report_period_end==utc(end), Doc.source_type=='report',
        Doc.document_type==args.report_type, Doc.visibility_scope==run.scope_type, Doc.owner_user_id==(uid or None))
        .join(Version, Version.id==Doc.current_version_id).where(Version.document_id==Doc.id, Version.status=='active')
        .add_columns(Version)).first()
    if not found:
        if run.document_id and not db.scalar(visible(user).where(Doc.id==run.document_id)):
            return empty
        return dict(empty, status='unavailable' if run.status=='failed' else 'processing')
    doc, version = found
    data = version.report_data
    if not data or data['period'] != [str(start), str(end)] or data['report_type'] != args.report_type:
        return empty
    if not data['facts'] and not data['instances']:
        return dict(empty, warnings=['报告已生成，但统计周期内没有可核实的事实'])
    body = {key:data[key] for key in ('quality','facts','instances')}
    if args.instance_name or args.instance_id:
        matches = {k:v for k,v in body['instances'].items() if (not args.instance_id or str(args.instance_id)==k)
                   and (not args.instance_name or args.instance_name==v['name'])}
        if not matches:
            return empty
        body = {'instances':matches, 'quality':body['quality']}
    return dict(status='available' if data['quality']['status']=='available' else 'partial',
        hits=[dict(doc_id=doc.id, title=doc.title, version_id=version.id, version_number=version.version_number,
                   source_locator={'heading':'报告统计事实'}, period_start=str(start), period_end=str(end),
                   content=json.dumps(body, ensure_ascii=False, indent=1))], warnings=[])
