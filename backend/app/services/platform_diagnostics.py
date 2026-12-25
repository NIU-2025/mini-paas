from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from time import monotonic
import re
from sqlalchemy import select

from app.core.config import settings
from app.models.agent import AgentRun
from app.models.embedding import Generation, IndexControl
from app.models.image_build_task import ImageBuildTask
from app.models.knowledge import ReportRun
from app.models.model_service import PersonalModelCurrent as Current, PersonalModelVersion as Version
from app.schemas.platform_action import IMAGE
from app.services import platform_controllers as ctl, workload_monitor as wm, workload_storage as storage
from app.services.monitoring.log_sanitizer import redact


def clean(value, limit=300):
    return re.sub(r'(?i)\bsk-[a-z0-9_-]+', '[REDACTED]', redact(value,limit))


def failed_tasks(db,args):
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=args.hours)
    items, unavailable = [], []
    if args.source in ('all','k8s_job'):
        try:
            jobs = ctl.inventory(db,kind='Job',page_size=wm.MAX_OBJECTS)
            unavailable.extend(jobs['unavailable'])
            for row in jobs['items']:
                failed = row['failed_at']
                if failed and failed.replace(tzinfo=None) >= cutoff:
                    items.append(dict(source='k8s_job',id=row['uid'],namespace=row['namespace'],name=row['name'],
                                      failed_at=failed.replace(tzinfo=None),status='Failed',error='Job Failed'))
        except Exception:
            unavailable.append('k8s_job')
    for source,model in [('agent',AgentRun),('report',ReportRun),('index_migration',Generation),('image_build',ImageBuildTask)]:
        if args.source not in ('all',source):
            continue
        try:
            error = Generation.error if model is Generation else model.error_code
            statuses = ('failed','scan_blocked') if model is ImageBuildTask else ('failed',)
            rows = db.execute(select(model.id,model.status,model.finished_at,error).where(
                model.status.in_(statuses), model.finished_at >= cutoff).order_by(model.finished_at.desc(),
                model.id.desc()).limit(args.limit)).all()
            for identifier,status,failed,reason in rows:
                items.append(dict(source=source,id=identifier,status=status,failed_at=failed,
                                  error=clean(reason,160) if reason else None))
        except Exception:
            db.rollback()
            unavailable.append(source)
    items.sort(key=lambda item:item['failed_at'],reverse=True)
    return dict(items=items[:args.limit], partial=bool(unavailable),unavailable_sources=unavailable,
                source='mysql,kubernetes',collected_at=datetime.now(timezone.utc),hours=args.hours)


def model_status(db,user,args):
    result = dict(source='mysql',collected_at=datetime.now(timezone.utc),note='仅反映配置与索引记录，未实时探测服务。')
    if args.scope != 'embedding':
        personal = {kind:dict(configured=False) for kind in ('llm','reranker')}
        rows = db.execute(select(Version.kind,Version.model_name,Version.enabled,Version.credential_ciphertext.is_not(None))
            .join(Current,Current.version_id==Version.id).where(Current.user_id==user.id,Version.user_id==user.id,
            Version.kind==Current.kind,Version.revoked_at.is_(None)))
        for kind,name,enabled,has_key in rows:
            personal[kind] = dict(model=clean(name),enabled=enabled,configured=bool(enabled and has_key))
        result['personal'] = personal
    if args.scope != 'personal':
        state = db.get(IndexControl,1)
        def generation(identifier):
            if identifier is None:
                return None
            row = db.execute(select(Generation.id, Generation.model, Generation.status, Generation.dimensions,
                Generation.documents, Generation.done_docs, Generation.failures, Generation.finished_at)
                .where(Generation.id==identifier)).mappings().first()
            return {**row,'model':clean(row['model'])} if row else None
        latest = db.scalar(select(Generation.id).order_by(Generation.id.desc()).limit(1))
        result['embedding'] = dict(active=generation(state.active_id) if state else None,
            migration=generation(state.job_id) if state else None,latest=generation(latest),frozen=state.frozen if state else None)
    return result


def logs(core,pod,container,lines,previous,limit=8192):
    if container not in [c.name for c in (pod.spec.containers or []) + (pod.spec.init_containers or [])]:
        raise ValueError('unknown container')
    text = core.read_namespaced_pod_log(pod.metadata.name,pod.metadata.namespace,container=container,
        tail_lines=lines,limit_bytes=limit,timestamps=True,previous=previous,_request_timeout=wm.TIMEOUT)
    wm.ensure_same_pod(core,pod)
    safe = clean(text,limit).encode()
    return dict(container=container,previous=previous,logs=safe[:limit].decode(errors='ignore'),
                truncated=len(text.encode())>=limit or len(safe)>limit)


def containers(pod):
    rows = []
    for kind,specs,statuses in [('container',pod.spec.containers,pod.status.container_statuses),
                                ('init',pod.spec.init_containers,pod.status.init_container_statuses)]:
        by_name = {s.name:s for s in statuses or []}
        for spec in specs or []:
            status = by_name.get(spec.name)
            state = status.state if status else None
            last = status.last_state.terminated if status and status.last_state else None
            detail = (state.waiting or state.terminated) if state else None
            rows.append(dict(name=spec.name,type=kind,image=spec.image if IMAGE.fullmatch(spec.image or '') else None,
                ready=status.ready if status else None,restarts=status.restart_count if status else None,
                state=next((k for k in ('terminated','waiting','running') if state and getattr(state,k)), 'unknown'),
                reason=clean(detail.reason) if detail else None,last_reason=clean(last.reason) if last else None,
                exit_code=getattr(detail,'exit_code',None),last_exit_code=last.exit_code if last else None,
                resources={k:{r:v for r,v in (getattr(spec.resources,k,None) or {}).items() if r in ('cpu','memory')}
                           for k in ('requests','limits')}))
    return rows


def pod_summary(pod):
    state, text, reason = wm.classify_status(pod)
    return dict(name=pod.metadata.name,namespace=pod.metadata.namespace,uid=pod.metadata.uid,
                state=state,reason=clean(reason or text),node=pod.spec.node_name,containers=containers(pod))


def evidence(core,pod,include_logs=False,container=None):
    row, missing = pod_summary(pod), []
    try:
        row['events'] = [{**e,'message':clean(e['message']),'reason':clean(e['reason'],100)}
                         for e in wm.kube.events(core,pod)[:5]]
    except Exception:
        missing.append('events')
    try:
        row['volumes'] = [{k:v for k,v in claim.items() if k!='mounts'} for claim in storage.pod_claims(core,pod)[:8]]
    except Exception:
        missing.append('pvc')
    if include_logs and row['state']=='abnormal':
        suspects = [c for c in row['containers'] if (not container or c['name']==container)
                    and (c['ready'] is False or c['last_exit_code']) and c['exit_code'] != 0]
        if suspects:
            suspect = next((c for c in suspects if c['last_exit_code']),suspects[0])
            try:
                row['log'] = logs(core,pod,suspect['name'],50,bool(suspect['last_exit_code']),4096)
            except Exception:
                missing.append('logs')
    wm.ensure_same_pod(core,pod)
    row['unavailable_sources'] = missing
    return row


def diagnose(db,user,args):
    deadline = monotonic()+min(settings.agent_platform_diagnosis_timeout_seconds,settings.agent_run_timeout_seconds)-0.5
    missing, items, target = [], [], {}
    if args.kind=='Pod':
        candidates = None
    else:
        obj = ctl.read(db,args.kind,args.namespace,args.name)
        if args.uid and obj.metadata.uid != args.uid:
            raise LookupError()
        target = ctl.controller_row(obj,args.kind)
        target['conditions'] = [dict(type=c.type,status=c.status,reason=clean(c.reason,120),
            message=clean(c.message),time=c.last_transition_time) for c in (getattr(obj.status,'conditions',None) or [])[:5]]
        try:
            candidates = {p.metadata.uid:p for p in ctl.related_pods(obj,args.kind)}
        except Exception:
            candidates = {}
            missing.append('ownerReferences')
    try:
        rows,_,_,_,_,_ = wm.page_snapshot(db,user)
        core,_ = wm.make_instance_clients()
    except PermissionError:
        raise
    except Exception:
        if not target:
            raise
        rows = []
        missing.append('pods')
    selected = [r for r in rows if r['namespace']==args.namespace and (
        (r['name']==args.name and (not args.uid or r['uid']==args.uid)) if candidates is None
        else r['uid'] in candidates and r['category']=='platform')]
    selected.sort(key=lambda r:r['state']!='abnormal')
    if candidates is not None and len(selected)<len(candidates):
        missing.append('pods_changed_or_excluded')
    if candidates is None and not selected:
        raise LookupError()
    if candidates is None:
        target = {k:selected[0][k] for k in ('name','namespace','uid','controller')}
    def collect(row, collect_logs):
        pod = candidates[row['uid']] if candidates is not None else wm.kube.read_pod(core,args.namespace,args.name)
        if pod.metadata.uid != row['uid'] or pod.metadata.resource_version != row['resource_version']:
            raise LookupError()
        return {**evidence(core,pod,collect_logs,args.container),
                **{k:row.get(k) for k in ('cpu_usage_millicores','memory_usage_bytes','metrics_collected_at')}}
    pool = ThreadPoolExecutor(max_workers=min(3,max(1,settings.agent_max_parallel_read_tools)))
    try:
        futures = {pool.submit(collect,row,args.include_logs and i<3):row for i,row in enumerate(selected[:5])}
        done,_ = wait(futures,timeout=max(0,deadline-monotonic()))
        for future,row in futures.items():
            if future not in done:
                missing.append('timeout/'+row['name'])
                continue
            try:
                item = future.result()
                items.append(item)
                missing.extend(row['name']+'/'+key for key in item['unavailable_sources'])
            except Exception:
                missing.append('pod/'+row['name'])
    finally:
        pool.shutdown(wait=False,cancel_futures=True)
    facts = [x for item in items for x in [item['reason'],*(e['reason'] for e in item.get('events',[])),
             *(c[k] for c in item['containers'] for k in ('reason','last_reason'))]]
    facts.extend(c['reason'] for c in target.get('conditions',[]))
    tips = {'ImagePullBackOff':'检查镜像引用、拉取权限与仓库可达性','ErrImagePull':'检查镜像是否存在及拉取权限',
            'OOMKilled':'核对内存峰值和上限','FailedScheduling':'核对节点资源、调度限制与卷绑定',
            'CrashLoopBackOff':'检查上一次退出码和容器日志','ProgressDeadlineExceeded':'检查未就绪副本和更新策略'}
    suggestions = [v for k,v in tips.items() if k in facts]
    if any(v['phase']=='Pending' for item in items for v in item.get('volumes',[])):
        suggestions.append('检查待绑定 PVC 的 StorageClass 和容量')
    return dict(target=target,total=len(selected),items=items,suggestions=suggestions,
        partial=bool(missing),unavailable_sources=missing,truncated=len(selected)>5,
        source='kubernetes,metrics-server',collected_at=datetime.now(timezone.utc))
