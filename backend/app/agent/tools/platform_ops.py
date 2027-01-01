"""Read-only administrator workload observations."""
from datetime import datetime, timezone
from typing import Literal

from pydantic import Field, model_validator
from app.services import platform_diagnostics as diag
from app.schemas.platform_action import Name, Label, IMAGE
from app.core.config import settings
from sqlalchemy import select

from app.agent.tools.registry import Tool
from app.models.agent import OperationAudit
from app.services import platform_controllers, workload_monitor, workload_storage
from app.services.operation_service import operation_info
from app.services.monitoring.log_sanitizer import redact


def register(registry, Input):
    class WorkloadList(Input):
        category: Literal['all', 'cluster', 'platform', 'instances', 'other'] = 'all'
        namespace: str = Field(default='', max_length=253)
        node: str = Field(default='', max_length=253)
        keyword: str = Field(default='', max_length=128)
        page: int = Field(default=1, ge=1)
        limit: int = Field(default=20, ge=1, le=50)

    class PodInput(Input):
        namespace: Label
        pod_name: Name
        uid: str | None = Field(default=None, pattern=r'^[A-Za-z0-9-]{1,128}$')

    class PodLogs(Input):
        namespace: Label
        pod_name: Name
        uid: str = Field(pattern=r'^[A-Za-z0-9-]{1,128}$')
        container: Label
        tail_lines: int = Field(default=50, ge=1, le=200)
        previous: bool = False

    class ControllerInput(Input):
        kind: Literal['Deployment', 'StatefulSet', 'CronJob', 'Job']
        namespace: Label
        name: Name
        uid: str | None = Field(default=None, pattern=r'^[A-Za-z0-9-]{1,128}$')

    class ControllerDetail(ControllerInput):
        include_pods: bool = True

    class ControllerUsage(ControllerInput):
        denominator: Literal['requests','limits'] = 'limits'

    def usage(db,user,args):
        from app.agent.controller_metrics import read_usage
        admin(db,user)
        return read_usage(db,args)

    class ControllerList(Input):
        names: list[Name] = Field(default_factory=list,max_length=10)
        kind: Literal['Deployment', 'StatefulSet', 'CronJob', 'Job'] | None = None
        namespace: str = Field(default='', max_length=253)
        keyword: str = Field(default='', max_length=128)
        page: int = Field(default=1, ge=1)
        limit: int = Field(default=20, ge=1, le=50)

    class StorageList(Input):
        kind: Literal['pvc', 'pv']
        namespace: str = Field(default='', max_length=253)
        keyword: str = Field(default='', max_length=128)
        page: int = Field(default=1, ge=1)
        limit: int = Field(default=20, ge=1, le=50)

    class StorageDetail(Input):
        kind: Literal['pvc', 'pv']
        name: Name
        namespace: Label | None = None
        uid: str | None = Field(default=None, pattern=r'^[A-Za-z0-9-]{1,128}$')

        @model_validator(mode='after')
        def identity(self):
            if (self.kind=='pvc') != bool(self.namespace):
                raise ValueError('namespace is required only for PVC')
            return self

    class OperationInput(Input):
        operation_id: str | None = Field(default=None, pattern=r'^[A-Za-z0-9-]{1,36}$')
        recent: bool = False
        hours: int = Field(default=24, ge=1, le=168)
        limit: int = Field(default=5, ge=1, le=20)

        @model_validator(mode='after')
        def one_target(self):
            if self.recent == bool(self.operation_id):
                raise ValueError('choose operation_id or recent')
            return self

    class FailedTasks(Input):
        source: Literal['all','k8s_job','agent','image_build','report','index_migration'] = 'all'
        hours: int = Field(default=24, ge=1, le=168)
        limit: int = Field(default=20, ge=1, le=50)

    class ModelStatus(Input):
        scope: Literal['all','embedding','personal'] = 'all'

    class Diagnosis(ControllerInput):
        kind: Literal['Deployment','StatefulSet','CronJob','Job','Pod']
        include_logs: bool = True
        container: Label | None = None

    def failed(db,user,args):
        admin(db,user)
        return diag.failed_tasks(db,args)

    def models(db,user,args):
        admin(db,user)
        return diag.model_status(db,user,args)

    def diagnose(db,user,args):
        admin(db,user)
        return diag.diagnose(db,user,args)

    def admin(db, user):
        from app.models import User
        from sqlalchemy.orm import selectinload
        actor = db.scalar(select(User).where(User.id==user.id).options(selectinload(User.roles))
                          .execution_options(populate_existing=True))
        if not actor or actor.status!='active' or 'admin' not in workload_monitor._roles(actor):
            raise PermissionError('administrator required')

    def list_abnormal(db, user, args):
        rows, _, available, _, collected, _ = workload_monitor.page_snapshot(db, user)
        def match(value, query):
            return not query or query.lower() in str(value or '').lower()
        selected = [row for row in rows if row['state'] == 'abnormal'
                    and (args.category == 'all' or row['category'] == args.category)
                    and match(row['namespace'], args.namespace)
                    and match(row.get('node_name'), args.node)
                    and match(row['name'], args.keyword)]
        selected.sort(key=lambda row: (row['namespace'], row['name'], row['uid']))
        keys = ('name', 'namespace', 'uid', 'resource_version', 'category', 'state', 'state_reason',
                'created_at', 'node_name', 'ready_count', 'container_count', 'restart_count', 'controller',
                'owner_id', 'owner_name', 'instance_id', 'instance_name', 'ownership_unverified')
        items = []
        for row in selected[(args.page-1)*args.limit:args.page*args.limit]:
            created = row.get('created_at')
            if created and not created.tzinfo:
                created = created.replace(tzinfo=timezone.utc)
            items.append({**{key:row.get(key) for key in keys},
                          'age_seconds':max(0,int((collected-created).total_seconds())) if created else None})
        return {'items':items,
                'total': len(selected), 'page': args.page, 'metrics_available': available,
                'source': 'kubernetes', 'collected_at': collected}

    def find_pod(db, user, args):
        rows, _, _, _, collected, _ = workload_monitor.page_snapshot(db, user)
        row = next((item for item in rows if item['namespace'] == args.namespace and item['name'] == args.pod_name
                    and (args.uid is None or item['uid'] == args.uid)), None)
        if not row:
            raise LookupError('Pod 不存在或不可访问')
        verified, pod, core = workload_monitor.visible_pod(db, user, args.namespace, args.pod_name, row['uid'])
        return verified, pod, core, collected

    def pod_detail(db, user, args):
        row, pod, core, collected = find_pod(db, user, args)
        evidence = diag.evidence(core,pod)
        keys = ('resource_version','category','state_reason','ready_count','container_count','restart_count',
                'owner_id','owner_name','instance_id','instance_name','ownership_unverified','controller','phase',
                'cpu_usage_millicores','memory_usage_bytes','metrics_available','metrics_collected_at',
                'cpu_requests_millicores','cpu_limits_millicores','memory_requests_bytes','memory_limits_bytes')
        return {**evidence, 'images':runtime_images(pod), **{k:row.get(k) for k in keys},'source':'kubernetes,metrics-server',
                'partial':bool(evidence['unavailable_sources']),'collected_at':collected}

    def pod_owner(db, user, args):
        row, pod, core, collected = find_pod(db, user, args)
        workload_monitor.ensure_same_pod(core, pod)
        keys = ('name', 'namespace', 'uid', 'resource_version', 'category', 'controller', 'owner_id',
                'owner_name', 'instance_id', 'instance_name', 'ownership_unverified')
        data = {key: row.get(key) for key in keys}
        if row.get('ownership_unverified'):
            data.update(controller=None,ownership='unknown')
        elif row['category']=='platform':
            from app.services.platform_operations import verified_owner
            try:
                data['controller'] = verified_owner(db,pod)
            except Exception:
                data['controller'] = None
            data['ownership'] = 'verified' if data['controller'] else 'unknown'
        elif row['category']!='instances':
            data.update(controller=None,ownership='unknown')
        else:
            data['ownership'] = 'verified'
        return {'data':data,'source':'kubernetes,mysql','collected_at':collected}

    def pod_logs(db, user, args):
        _, pod, core, collected = find_pod(db, user, args)
        return {'source':'kubernetes','collected_at':collected,
                **diag.logs(core,pod,args.container,args.tail_lines,args.previous)}

    def runtime_images(pod):
        import re
        rows = []
        for field, kind in (('container_statuses','container'),('init_container_statuses','init')):
            for status in getattr(pod.status, field, None) or []:
                image = getattr(status,'image',None) or ''
                digest = getattr(status,'image_id',None) or ''
                value = re.sub(r'^(?:docker-pullable|docker|containerd|cri-o)://','',digest)
                rows.append(dict(name=status.name,type=kind,
                    image=image if IMAGE.fullmatch(image) else None,
                    imageID=digest if len(digest)<=512 and (IMAGE.fullmatch(value) or re.fullmatch(r'sha256:[a-fA-F0-9]{64}',value)) else None))
        return rows

    def controller_detail(db, user, args):
        admin(db, user)
        obj = platform_controllers.read(db, args.kind, args.namespace, args.name)
        if args.uid and obj.metadata.uid != args.uid:
            raise LookupError('控制器已变化')
        document = platform_controllers.raw_document(args.kind, args.namespace, args.name, obj)
        spec = document.get('spec') or {}
        template = (spec.get('jobTemplate', {}).get('spec', {}).get('template', {})
                    if args.kind == 'CronJob' else spec.get('template', {}))
        podspec = template.get('spec', {}) or {}
        containers = []
        for key, kind in (('containers', 'container'), ('initContainers', 'init')):
            for container in podspec.get(key, []):
                resources = container.get('resources') or {}
                image = container.get('image')
                # Credentials are not valid container image identifiers and must never reach the model.
                if image and not IMAGE.fullmatch(image):
                    image = '[REDACTED]'
                containers.append({'name': container.get('name'), 'type': kind,
                    'image': redact(image, 512) if image else None,
                    'resources': {group: {k: v for k, v in (resources.get(group) or {}).items() if k in ('cpu', 'memory')}
                                  for group in ('requests', 'limits')}})
        missing, pods = [], []
        try:
            related = platform_controllers.related_pods(obj,args.kind) if getattr(args,'include_pods',True) else []
            related.sort(key=lambda p:workload_monitor.classify_status(p)[0]!='abnormal')
            pods = [{**{k:v for k,v in diag.pod_summary(p).items() if k!='containers'},'images':runtime_images(p)} for p in related[:settings.agent_max_list_items]]
            if len(related)>settings.agent_max_list_items:
                missing.append('additional_pods')
        except Exception:
            missing.append('pods')
        strategy = spec.get('strategy') or spec.get('updateStrategy') or {}
        return {**platform_controllers.controller_row(obj,args.kind),'source':'kubernetes',
                'collected_at':datetime.now(timezone.utc),'containers':containers,'replicas':spec.get('replicas'),
                'strategy':strategy.get('type'),'partition':(strategy.get('rollingUpdate') or {}).get('partition'),
                'paused':spec.get('paused',False),'pods':pods,'partial':bool(missing),'unavailable_sources':missing}

    class IndexList(Input):
        page: int = Field(default=1, ge=1)
        limit: int = Field(default=20, ge=1, le=50)

    def index_jobs(db,user,args):
        from app.models.knowledge import KnowledgeJob
        from sqlalchemy import func
        admin(db,user)
        total = db.scalar(select(func.count()).select_from(KnowledgeJob))
        jobs = db.scalars(select(KnowledgeJob).order_by(KnowledgeJob.id.desc())
                          .offset((args.page-1)*args.limit).limit(args.limit))
        return dict(total=total, page=args.page, limit=args.limit, source='mysql',
                    collected_at=datetime.now(timezone.utc),
                    items=[dict(id=j.id, type=j.job_type, status=j.status, step=j.current_step,
                                progress=j.progress_percent) for j in jobs])

    def controller_list(db,user,args):
        admin(db,user)
        rows = platform_controllers.inventory(db,args.keyword,args.namespace,args.kind,args.page,args.limit,
                                              **({'names':set(args.names)} if args.names else {}))
        return {**rows,'collected_at':datetime.now(timezone.utc),'source':'kubernetes','partial':bool(rows['unavailable']),'unavailable_sources':rows['unavailable']}

    def storage_rows(db, user, kind):
        admin(db, user)
        _, claims, volumes, _ = workload_storage.inventory()
        workload_storage.associate_owners(db,claims,volumes)
        for volume in volumes:
            volume['bound_verified'] = bool(volume['claim_uid'])
        rows = claims if kind == 'pvc' else volumes
        # Inventory includes Kubernetes labels and topology; neither is needed for the model.
        return [{k: v for k, v in row.items() if k not in ('_ownership_labels', 'node_affinity', 'volume_source')}
                for row in rows]

    def storage_list(db, user, args):
        if args.kind == 'pv' and args.namespace:
            raise ValueError('PV 不使用 namespace')
        rows = [row for row in storage_rows(db, user, args.kind)
                if args.keyword.lower() in row['name'].lower()
                and (not args.namespace or args.namespace.lower() in row.get('namespace', '').lower())]
        rows.sort(key=lambda row: (row.get('namespace', ''), row['name']))
        return {'items': rows[(args.page-1)*args.limit:args.page*args.limit], 'total': len(rows),
                'source': 'kubernetes', 'collected_at': datetime.now(timezone.utc)}

    def storage_detail(db, user, args):
        row = next((row for row in storage_rows(db, user, args.kind) if row['name'] == args.name
                    and (args.kind == 'pv' or row.get('namespace') == args.namespace)
                    and (not args.uid or row.get('uid') == args.uid)), None)
        if row is None:
            raise LookupError('存储资源不存在或已变化')
        if row.get('bound_verified') and not row.get('usage'):
            ns = row.get('namespace') or row.get('claim_namespace')
            claim = row['name'] if args.kind=='pvc' else row['claim_name']
            uid = row['uid'] if args.kind=='pvc' else row['claim_uid']
            core,_ = workload_monitor.make_instance_clients()
            current = core.read_namespaced_persistent_volume_claim(claim,ns,_request_timeout=workload_monitor.TIMEOUT)
            if current.metadata.uid!=uid or current.spec.volume_name!=(row['pv_name'] if args.kind=='pvc' else row['name']):
                raise LookupError()
            sample = workload_storage.volume_metrics(ns,claim,current.metadata.creation_timestamp)
            if sample:
                workload_storage.save(ns,claim,uid,sample)
                row['usage'] = sample
        row['usage_status'] = 'available' if row.get('usage') else 'unknown'
        return {'data': row, 'source': 'kubernetes', 'collected_at': datetime.now(timezone.utc)}

    def operation_status(db, user, args):
        admin(db, user)
        if args.recent:
            from datetime import timedelta
            cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=args.hours)
            rows = db.scalars(select(OperationAudit).where(OperationAudit.resource_type.in_(('controller','pod')),
                OperationAudit.created_at>=cutoff).order_by(OperationAudit.created_at.desc(),OperationAudit.id.desc()).limit(args.limit))
            return dict(items=[operation_info(row) for row in rows],source='mysql',collected_at=datetime.now(timezone.utc))
        operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == args.operation_id,
            OperationAudit.resource_type.in_(('controller', 'pod')))).first()
        if operation is None:
            raise LookupError('操作不存在')
        from app.services.platform_operations import refresh_observation
        refresh_observation(db,operation)
        return {'source': 'mysql', 'collected_at': datetime.now(timezone.utc), 'data': operation_info(operation)}

    for name, description, schema, handler in (
        ('list_recent_failed_tasks','查询最近失败任务及来源',FailedTasks,failed),
        ('get_model_service_status','查询本人的模型配置和平台 Embedding 迁移状态',ModelStatus,models),
        ('diagnose_platform_workload','诊断控制器或 Pod，收集状态、事件和异常容器日志',Diagnosis,diagnose),
        ('list_abnormal_workloads', '查询工作负载异常 Pod', WorkloadList, list_abnormal),
        ('get_workload_pod_detail', '查询授权范围内 Pod 状态和资源', PodInput, pod_detail),
        ('get_workload_pod_logs', '查询授权 Pod 的有限脱敏日志', PodLogs, pod_logs),
        ('get_pod_owner', '查询 Pod 经验证的归属', PodInput, pod_owner),
        ('get_platform_controller_detail', '查询允许范围内控制器的容器镜像和资源配置', ControllerDetail, controller_detail),
        ('list_knowledge_index_jobs','查询平台知识库索引任务进度和状态',IndexList,index_jobs),
        ('get_platform_controller_usage','按控制器归属汇总 Pod 实时 CPU、内存及使用率',ControllerUsage,usage),
        ('list_platform_controllers', '查询白名单中的平台控制器', ControllerList, controller_list),
        ('list_storage_resources', '查询存储卷及绑定状态', StorageList, storage_list),
        ('get_storage_resource_detail', '查询指定存储卷的绑定和使用量', StorageDetail, storage_detail),
        ('get_platform_operation_status', '查询平台操作状态', OperationInput, operation_status),
    ):
        registry.register(Tool(name, description, schema, handler, frozenset({'admin'}), resource_scope='cluster',
            timeout_seconds=settings.agent_platform_diagnosis_timeout_seconds if name=='diagnose_platform_workload' else 15))
