"""Platform changes are rebuilt from validated DTOs. Only submit() can mutate."""
from app.services.system_logs import observe as observe_event
from copy import deepcopy
from datetime import timedelta
import json
from kubernetes.client.exceptions import ApiException
from kubernetes.utils.quantity import parse_quantity
from sqlalchemy import select, update

from app.agent.runs import utcnow
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import User
from app.models.agent import AgentRun, AgentToolExecution, OperationAudit
from app.schemas.platform_action import ACTIONS, WRITES, Container, Image, Resources, Scale, Schedule, Suspend, DeletePod, IMAGE
from app.services import platform_controllers as ctl, workload_monitor as workloads
from app.services.operation_service import payload_hash


class InvalidChange(ValueError):
    pass


def namespace_allowed(db, namespace):
    system = {'kube-system', 'kube-public', 'kube-node-lease', 'monitoring', 'calico-system'}
    system.update(x.strip() for x in settings.workload_system_namespaces.split(','))
    return (namespace not in system and namespace in {x.strip() for x in settings.workload_platform_namespaces.split(',')}
            and db.scalar(select(User.id).where(User.namespace_name == namespace).limit(1)) is None)


def container_path(spec, args):
    key = 'containers' if args.container_type == 'container' else 'initContainers'
    pod = spec['template']['spec']
    matches = [(k, i) for k in ('containers', 'initContainers') for i, c in enumerate(pod.get(k, []))
               if c['name'] == args.container_name]
    if len(matches) != 1 or matches[0][0] != key:
        raise InvalidChange('容器名称或类型不明确，请重新查询。')
    return ('template', 'spec', key, matches[0][1])


def lookup(obj, path):
    for key in path:
        obj = obj[key] if isinstance(key, int) else obj.get(key)
        if obj is None:
            break
    return obj


def targets(spec, args):
    if isinstance(args, Container):
        path = container_path(spec, args)
        if isinstance(args, Image):
            return {path + ('image',): args.image}
        result = {}
        for group in ('requests', 'limits'):
            for key, unit, suffix in [('cpu','m','m'), ('memory','mib','Mi')]:
                value = getattr(args, f'{group}_{key}_{unit}')
                if value is not None:
                    result[path + ('resources', group, key)] = f'{value}{suffix}'
        return result
    field = 'replicas' if isinstance(args, Scale) else 'schedule' if isinstance(args, Schedule) else 'suspend'
    return {(field,): getattr(args, field)}


def equivalent(path, old, new):
    if old is not None and path[-1] in ('cpu', 'memory'):
        return parse_quantity(old) == parse_quantity(new)
    return ctl.same_value(old, new)


def build_patch(document, args):
    spec, meta = deepcopy(document['spec']), document['metadata']
    patch = [{'op': 'test', 'path': '/metadata/' + key, 'value': meta[key]} for key in ('uid','resourceVersion')]
    diff = []
    if isinstance(args, Container):
        prefix = container_path(spec, args)
        patch.append({'op':'test', 'path':'/spec/' + '/'.join(map(str, prefix)) + '/name', 'value':args.container_name})
    for path, value in targets(spec, args).items():
        old = lookup(spec, path)
        if equivalent(path, old, value) or (path == ('suspend',) and old is None and value is False):
            continue
        if path[-1] == 'image' and (not old or not IMAGE.fullmatch(old)):
            raise InvalidChange('现有镜像引用无法安全预览。')
        parent, pointer = spec, '/spec'
        for key in path[:-1]:
            pointer += '/' + str(key)
            if isinstance(parent, dict) and key not in parent:
                patch.append({'op':'add','path':pointer,'value':{}})
                parent[key] = {}
            parent = parent[key]
        key = path[-1]
        pointer += '/' + key
        patch.append({'op':'replace' if key in parent else 'add', 'path':pointer, 'value':value})
        diff.append({'path':pointer, 'label':'.'.join(path[-2:]) if key in ('cpu','memory') else key,
                     'before':old, 'after':value, 'before_present':key in parent, 'after_present':True})
        parent[key] = value
    if isinstance(args, Resources):
        res = lookup(spec, prefix).get('resources') or {}
        for key in ('cpu', 'memory'):
            request, limit = [res.get(group, {}).get(key) for group in ('requests','limits')]
            if request is not None and limit is not None and parse_quantity(request) > parse_quantity(limit):
                raise InvalidChange(f'{key} 的请求量不能高于上限，请明确需要调整的字段。')
    return spec, patch, diff


@observe_event('platform', 'kubernetes', success='completed')
def check_admission(args, baseline, expected, patch):
    response = ctl.patch_controller(args.kind, args.namespace, args.name, patch, True, raw=True)
    try:
        actual = json.loads(response.read(2 * 1024 * 1024 + 1))
    finally:
        response.close()
    for path, value in targets(expected, args).items():
        if not equivalent(path, lookup(actual['spec'], path), value):
            raise InvalidChange('试运行结果与申请不符。')
        # Normalize only approved resource quantities (e.g. 1000m -> 1).
        if path[-1] in ('cpu', 'memory'):
            lookup(actual['spec'], path[:-1])[path[-1]] = lookup(expected, path)
    ignored = {'generation','managedFields','resourceVersion'}
    def metadata(doc):
        return {k:v for k,v in doc['metadata'].items() if k not in ignored}
    if not ctl.same_value(actual['spec'], expected) or metadata(actual) != metadata(baseline):
        raise InvalidChange('准入检查产生了申请范围外的变更，请检查控制器。')


def risks(args, spec, controller=None):
    notes = []
    if isinstance(args, DeletePod):
        notes.append('仅删除此异常 Pod，不删除控制器或存储。控制器可能重建，孤立 Pod 不保证重建。')
    elif isinstance(args, (Schedule, Suspend)):
        notes.append('只影响后续调度，已运行的 Job 不会停止。时区为' +
                     (spec.get('timeZone') or '控制器管理器时区，具体值未知') + '。')
        if isinstance(args, Suspend) and not args.suspend:
            notes.append('恢复可能触发错过的调度。')
    elif isinstance(args, Scale):
        notes.append('调整副本数，自动伸缩器可能覆盖此值。')
        if args.replicas == 0:
            notes.append('服务将停止。后端缩至 0 后须通过独立 Kubernetes 管理途径恢复。')
    else:
        notes.append('更改 Pod 模板，可能引发滚动更新。试运行无法确认镜像可拉取或资源可调度。')
        strategy = spec.get('updateStrategy') or spec.get('strategy') or {}
        notes.append('更新策略为 ' + strategy.get('type', '默认'))
        if strategy.get('type') == 'OnDelete' or (strategy.get('rollingUpdate') or {}).get('partition'):
            notes.append('OnDelete 或分区策略可能保留旧版本 Pod，不会自动删除。')
        if spec.get('paused') or spec.get('replicas') == 0:
            notes.append('当前暂停或副本为 0，模板更新后可能没有新 Pod 就绪。')
    if (controller or {}).get('name', args.name) in ('backend','mysql','postgresql','mini-paas-agent-recovery'):
        notes.append('关键服务变更可能造成平台中断、连接断开或核验延迟。请保留操作编号，恢复后查看操作记录，勿重复提交。')
    notes.append('若变更影响后端或数据库，当前对话可能断开。恢复后请到工具管理的业务操作审计核验，勿重复提交。')
    return notes


@observe_event('platform', 'kubernetes', success='completed')
def preflight(db, user, args, observed):
    if user.status != 'active' or 'admin' not in workloads._roles(user) or not namespace_allowed(db, args.namespace):
        raise InvalidChange('目标不允许操作。')
    if not observed or any(observed.get(k) != getattr(args,k) for k in ('kind','name','namespace')):
        raise InvalidChange('请先在本轮查询精确目标详情。')
    uid, version = observed.get('uid'), observed.get('resource_version')
    if not uid or not version:
        raise InvalidChange('缺少目标版本，请重新查询详情。')
    controller = reason = None
    patch, spec = [], {}
    if isinstance(args, DeletePod):
        if args.uid != uid:
            raise InvalidChange('Pod UID 已变化。')
        row, pod, core = workloads.visible_pod(db, user, args.namespace, args.name, uid)
        workloads.verify_abnormal(row, pod, core)
        if pod.metadata.resource_version != version or row.get('ownership_unverified'):
            raise InvalidChange('Pod 版本或归属已变化。')
        controller, reason = row.get('controller'), row.get('state_reason') or row['state_text']
        ref = workloads._controller(pod.metadata)
        if ref:
            owner = verified_owner(db, pod)
            if not owner:
                raise InvalidChange('无法验证平台控制器归属。')
            controller = owner
        diff = [dict(path='/pod',label='异常 Pod', before=uid, after='删除当前 UID',before_present=True,after_present=False)]
    else:
        obj = ctl.read(db, args.kind, args.namespace, args.name)
        if (obj.metadata.uid != uid or obj.metadata.resource_version != version or obj.metadata.deletion_timestamp
                or workloads._controller(obj.metadata)):
            raise InvalidChange('控制器版本或归属已变化，请重新查询。')
        doc = ctl.raw_document(args.kind, args.namespace, args.name, obj)
        spec = doc['spec']
        expected, patch, diff = build_patch(doc, args)
        if not diff:
            return None, None
        check_admission(args, doc, expected, patch)
    preview = dict(kind=args.kind, namespace=args.namespace, name=args.name, uid=uid, resource_version=version,
                   container_name=getattr(args,'container_name',None), container_type=getattr(args,'container_type',None),
                   changes=diff, risks=risks(args,spec,controller), controller=controller, reason=reason,
                   time_zone=spec.get('timeZone'), preflight='通过')
    return dict(arguments=args.model_dump(exclude_none=True), resource_name=args.name, namespace=args.namespace,
                platform_preview=preview), patch


def verified_owner(db, pod):
    ns = pod.metadata.namespace
    ref = workloads._controller(pod.metadata)
    if not ref:
        return None
    if ref.kind == 'ReplicaSet':
        _, apps = workloads.make_instance_clients()
        parent = apps.read_namespaced_replica_set(ref.name, ns, _request_timeout=workloads.TIMEOUT)
        if not ref.uid or parent.metadata.uid != ref.uid:
            return None
        ref = workloads._controller(parent.metadata)
        if not ref or ref.kind != 'Deployment':
            return None
    if not ref or ref.kind not in ctl.KINDS or not ref.uid:
        return None
    obj = ctl.read(db, ref.kind, ns, ref.name)
    if obj.metadata.uid != ref.uid:
        return None
    if ref.kind == 'Job' and (parent := workloads._controller(obj.metadata)):
        if parent.kind != 'CronJob' or not parent.uid or ctl.read(db,parent.kind,ns,parent.name).metadata.uid != parent.uid:
            return None
        ref = parent
    return dict(kind=ref.kind, name=ref.name, uid=ref.uid)


def sync_tool(db, op):
    db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == op.operation_id).values(
        execution_status=op.execution_status, result_summary=op.result_summary, error_code=op.error_code,
        finished_at=op.finished_at))


@observe_event('platform', 'kubernetes', success='completed')
def submit(db, run, operation, args, patch):
    # Unique while active. A concurrent approver cannot acquire the same resource.
    op_id, owner, epoch, run_id = operation.operation_id, run.lease_owner, run.execution_epoch, run.id
    operation.active_target = payload_hash([args.kind,args.namespace,args.name])
    operation.intent_committed_at = operation.started_at = utcnow()
    operation.execution_status = 'executing'
    operation.result_summary = '已记录执行意图，等待核验。'
    operation.after_state = dict(request='unknown', actual='pending', epoch=epoch,
        deadline=(utcnow()+timedelta(seconds=settings.agent_platform_rollout_timeout_seconds)).isoformat())
    version = operation.request_payload['platform_preview']['resource_version']
    sync_tool(db, operation)
    db.commit()
    generation, code, request = None, None, 'unknown'
    try:
        if isinstance(args, DeletePod):
            core = workloads.single_request_core()
            workloads.delete_current_pod(core, args.namespace, args.name, args.uid, version)
        else:
            response = ctl.patch_controller(args.kind,args.namespace,args.name,patch,False)
            generation = response.metadata.generation
        request = 'accepted'
    except ApiException as exc:
        if exc.status in (400,401,403,404,409,422,429):
            request, code = 'rejected', 'KUBERNETES_' + str(exc.status)
    except Exception:
        pass
    run = db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update().execution_options(populate_existing=True))
    if not run or run.lease_owner != owner or run.execution_epoch != epoch or not run.lease_until or run.lease_until <= utcnow():
        db.rollback()
        return dict(ok=False,message='请求结果待核验，请查看操作记录，勿重复提交。')
    op = db.scalar(select(OperationAudit).where(OperationAudit.operation_id==op_id).with_for_update().execution_options(populate_existing=True))
    if not op or op.finished_at or op.after_state.get('epoch')!=epoch:
        db.rollback()
        return dict(ok=False,message='请查看操作记录。')
    op.after_state = {**op.after_state, 'request':request, 'expected_generation':generation}
    op.execution_status = {'accepted':'accepted','rejected':'failed','unknown':'unknown'}[request]
    if request == 'rejected':
        op.finished_at, op.active_target, op.error_code = utcnow(), None, code
        op.after_state = {**op.after_state, 'actual':'not_started'}
    message = {'accepted':'Kubernetes 已受理，等待实际状态核验。','rejected':'Kubernetes 拒绝了请求。请重新查询目标。',
               'unknown':'请求响应未知，将只读核验，请勿重复提交。'}[request]
    op.result_summary = message
    sync_tool(db, op)
    db.commit()
    return dict(ok=request=='accepted',message=message + ' 操作编号 ' + op_id)


def observe(db, args, preview, previous):
    if not namespace_allowed(db, args.namespace):
        return 'unknown', '目标已不在授权范围。', {}
    if isinstance(args, DeletePod):
        core, _ = workloads.make_instance_clients()
        try:
            pod = workloads.kube.read_pod(core,args.namespace,args.name)
            if pod.metadata.uid == args.uid:
                return 'updating', '原 Pod 正在删除。' if pod.metadata.deletion_timestamp else '原 Pod 仍存在。', {}
        except ApiException as exc:
            if exc.status != 404:
                raise
        return 'completed', '原 UID 已不存在，未验证替代 Pod 健康状态。', {}
    obj = ctl.read(db,args.kind,args.namespace,args.name)
    if obj.metadata.uid != preview['uid']:
        return 'manual_attention','同名控制器已被替换。',{}
    status = obj.status
    spec = ctl.raw_document(args.kind,args.namespace,args.name,obj)['spec']
    data = dict(generation=obj.metadata.generation, observed_generation=getattr(status,'observed_generation',None))
    desired = targets(spec,args)
    data['fields'] = {path[-1] if len(path)==1 else '.'.join(map(str,path[-2:])):
                      lookup(spec,path) for path in desired}
    if isinstance(args,Image) and not IMAGE.fullmatch(next(iter(data['fields'].values())) or ''):
        data['fields'] = {}
    if any(not equivalent(path,lookup(spec,path),value) for path,value in desired.items()):
        return 'updating','当前配置与期望不一致，可能已被其他变更覆盖。',data
    if args.kind == 'CronJob':
        data.update(active=len(status.active or []),last_schedule_time=str(status.last_schedule_time or '') or None)
        return 'completed','调度配置已生效，未操作已启动的 Job。',data
    replicas = spec.get('replicas',1)
    data.update(desired=replicas, actual_replicas=status.replicas, ready=status.ready_replicas,
                updated=status.updated_replicas, available=getattr(status,'available_replicas',None))
    if not data['generation'] or (status.observed_generation or 0) < max(data['generation'],previous.get('expected_generation') or 0):
        return 'updating','等待控制器观察目标版本。',data
    for condition in status.conditions or []:
        if ((condition.type in ('ReplicaFailure','Failed') and condition.status == 'True') or
                (condition.type == 'Progressing' and condition.status == 'False')):
            data['reason'] = workloads.redact(condition.reason or condition.type,120)
            return 'failed','配置已生效，控制器报告更新失败。',data
    if not isinstance(args,Scale) and (not replicas or spec.get('paused')):
        return 'manual_attention','模板已更新，暂停或零副本状态下无法验证新 Pod 就绪。',data
    complete = all((data[key] or 0)==replicas for key in ('actual_replicas','ready','available'))
    if args.kind == 'StatefulSet':
        strategy = spec.get('updateStrategy',{})
        data.update(current_revision=status.current_revision, update_revision=status.update_revision)
        if strategy.get('type')=='OnDelete' or (strategy.get('rollingUpdate') or {}).get('partition'):
            return 'manual_attention','模板已更新，原策略可能保留旧版本 Pod，需人工核验。',data
        complete &= bool(status.update_revision and status.current_revision == status.update_revision)
    if not isinstance(args, Scale):
        complete &= status.updated_replicas == replicas
    if args.kind in ('Deployment','StatefulSet'):
        pods = ctl.related_pods(obj,args.kind)
        data['pod_count'] = len(pods)
        data['abnormal'] = [dict(name=p.metadata.name,reason=workloads.redact(reason or text,120))
            for p in pods for state,text,reason in [workloads.classify_status(p)] if state=='abnormal'][:5]
        complete &= len(pods) == replicas and all(
            workloads.classify_status(p)[0]=='normal' and any(
                c.type=='Ready' and c.status=='True' for c in p.status.conditions or []) for p in pods)
        if args.kind == 'StatefulSet':
            complete &= all((p.metadata.labels or {}).get('controller-revision-hash') == status.update_revision for p in pods)
    if complete:
        return 'completed','已核验服务停止。' if not replicas else '配置和副本状态已达到预期。',data
    return 'updating','配置已生效，等待副本就绪或旧副本退出。',data


def reconcile(op_id):
    # No model, credential, checkpoint or mutating Kubernetes dependency here.
    with SessionLocal() as db:
        op = db.scalar(select(OperationAudit).where(OperationAudit.operation_id==op_id).with_for_update())
        if not op or not op.active_target or not op.intent_committed_at or op.finished_at:
            return
        previous, snapshot, action, run_id = op.after_state, op.request_payload, op.action_type, op.run_id
        now = utcnow()
        if (action not in ACTIONS or payload_hash(snapshot) != op.payload_hash
                or previous.get('check_until','') > now.isoformat()
                or previous.get('checked_at','') > (now-timedelta(seconds=3)).isoformat()
                or (op.execution_status=='executing' and op.intent_committed_at > now-timedelta(seconds=15))):
            return
        previous = {**previous,'check_until':(now+timedelta(seconds=45)).isoformat()}
        op.after_state = previous
        db.commit()
        try:
            args = WRITES[ACTIONS[action]][1].model_validate(snapshot['arguments'])
            actual, message, evidence = observe(db,args,snapshot['platform_preview'],previous)
        except Exception:
            actual, message, evidence = 'unknown','暂时无法读取实际状态。',{}
        db.rollback()
        # Match the lock order used by the approval worker after all network I/O.
        if run_id:
            db.scalar(select(AgentRun.id).where(AgentRun.id == run_id).with_for_update())
        op = db.scalar(select(OperationAudit).where(OperationAudit.operation_id==op_id).with_for_update().execution_options(populate_existing=True))
        if (not op or not op.active_target or op.after_state != previous or op.finished_at
                or previous['check_until'] <= utcnow().isoformat()):
            return
        now = utcnow()
        if actual in ('unknown','updating') and now.isoformat() >= previous['deadline']:
            actual = 'manual_attention'
            message += '观察超时，请人工核验。'
        if previous['request']=='unknown':
            message = '原请求响应未知，仅报告实际状态。' + message
        op.after_state = {**previous,'check_until':'','actual':actual,'evidence':evidence,'checked_at':now.isoformat()}
        op.result_summary = message
        if actual in ('completed','failed','manual_attention'):
            op.execution_status = {'completed':'succeeded','failed':'failed','manual_attention':'unknown'}[actual]
            op.finished_at, op.active_target = now, None
            op.error_code = {'failed':'ROLLOUT_FAILED','manual_attention':'MANUAL_ATTENTION','completed':None}[actual]
        else:
            op.execution_status = 'accepted' if previous['request']=='accepted' else 'unknown'
        sync_tool(db, op)
        if op.finished_at and op.run_id:
            db.execute(update(AgentRun).where(AgentRun.id==op.run_id,AgentRun.status=='partial',
                AgentRun.finished_at.is_not(None)).values(
                status='succeeded' if actual=='completed' else 'partial' if actual=='manual_attention' else 'failed',
                error_code=op.error_code))
        db.commit()


def reconcile_batch():
    with SessionLocal() as db:
        ids = db.scalars(select(OperationAudit.operation_id).where(OperationAudit.active_target.is_not(None),
            OperationAudit.finished_at.is_(None)).order_by(OperationAudit.updated_at).limit(settings.agent_recovery_batch_size)).all()
    for op_id in ids:
        try:
            reconcile(op_id)
        except Exception:
            import logging
            logging.getLogger(__name__).warning('Platform observation failed for %s',op_id)


def refresh_observation(db, operation):
    if operation.active_target and operation.intent_committed_at and not operation.finished_at:
        operation_id = operation.operation_id
        db.rollback()
        reconcile(operation_id)
        db.refresh(operation)
