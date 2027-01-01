from types import SimpleNamespace
from typing import Annotated, Literal
from graphlib import TopologicalSorter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select, func
from app.models import ContainerImage, Instance, User, UserResourceQuota
from app.services import monitoring_service
from app.services.monitoring.log_sanitizer import redact as _redact  # noqa: F401 - compatibility export
from app.services.monitoring.promql_catalog import TimeRange
from app.services.resource_quota_service import serialize_user_quota
from app.agent.tools.registry import Tool, ToolRegistry
from app.core.config import settings
from app.core.instance_options import CPU_OPTIONS_MILLICORES, MEMORY_OPTIONS_MIB, STORAGE_OPTIONS_GIB, resource_bounds
from app.schemas.instance import InstanceCreate


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=63, pattern=r'^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$')]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class EmptyInput(Input):
    pass


class CatalogInput(Input):
    page: int = Field(1, ge=1, le=10000)
    limit: int = Field(100, ge=1, le=100)


class InstanceInput(Input):
    instance_id: int = Field(gt=0)


class PlannedOperation(Input):
    action: Literal['create', 'start', 'stop', 'restart', 'delete']
    arguments: InstanceCreate | InstanceInput
    depends_on: list[int] = Field(default_factory=list, max_length=4,
                                  description='本计划中须先成功的操作序号，从 0 开始')

    @model_validator(mode='after')
    def matching_arguments(self):
        schema = InstanceCreate if self.action == 'create' else InstanceInput
        if not isinstance(self.arguments, schema):
            raise ValueError('arguments do not match action')
        return self

    @property
    def key(self):
        if self.action == 'create':
            return 'name:' + self.arguments.name
        return f'instance:{self.arguments.instance_id}'


class OperationPlanInput(Input):
    operations: list[PlannedOperation] = Field(min_length=1, max_length=5)

    def dependencies(self):
        edges = {}
        for index, item in enumerate(self.operations):
            deps = set(item.depends_on)
            if len(deps) != len(item.depends_on) or any(d < 0 or d >= len(self.operations) or d == index for d in deps):
                raise ValueError('invalid dependency')
            for j, previous in enumerate(self.operations[:index]):
                if previous.key == item.key:
                    if previous.action == item.action or previous.action == 'delete':
                        raise ValueError('duplicate operation or deleted target')
                    deps.add(j)
                if {item.action, previous.action} <= {'create', 'delete'} and 'create' in (item.action, previous.action):
                    deps.add(j)
            edges[index] = sorted(deps)
        TopologicalSorter(edges).prepare()
        return edges

    @model_validator(mode='after')
    def valid_graph(self):
        self.dependencies()
        return self


class LogInput(InstanceInput):
    tail_lines: int = Field(default=100, ge=1, le=500)


class NodeInput(Input):
    node_name: Name


class HistoryInput(Input):
    time_range: TimeRange = '1h'


class InstanceHistoryInput(InstanceInput, HistoryInput):
    pass


class NodeHistoryInput(NodeInput, HistoryInput):
    pass


class ComponentLogInput(Input):
    pod_name: Name
    container: Name | None = None
    tail_lines: int = Field(default=100, ge=1, le=500)


class NamespaceInput(Input):
    namespace: Name


class UserInput(Input):
    user_id: int = Field(gt=0)


class PodListInput(Input):
    limit: int = Field(default=50, ge=1, le=100)


class AdminEventInput(Input):
    instance_id: int | None = Field(default=None, gt=0)
    namespace: Name | None = None
    pod_name: Name | None = None

    @model_validator(mode='after')
    def validate_target(self):
        if not ((self.instance_id is not None and self.namespace is None and self.pod_name is None)
                or (self.instance_id is None and self.namespace is not None and self.pod_name is not None)):
            raise ValueError('provide an instance or a namespace and pod')
        return self


def _is_admin(user):
    return any(role.role_code == 'admin' for role in user.roles)


def _instance(db, user, instance_id):
    instance = db.get(Instance, instance_id)
    if instance is None or (instance.user_id != user.id and not _is_admin(user)):
        raise PermissionError('instance not accessible')
    owner = user if instance.user_id == user.id else db.get(User, instance.user_id)
    if owner is None:
        raise PermissionError('instance owner missing')
    return instance, owner


def _instance_summary(instance):
    return {'id': instance.id, 'name': instance.name, 'image_ref': instance.image_ref,
            'creation_status': instance.creation_status, 'desired_state': instance.desired_state,
            'operation_status': instance.operation_status, 'cpu_millicores': instance.cpu_millicores,
            'memory_mib': instance.memory_mib, 'storage_gib': instance.storage_gib}


def list_my_instances(db, user, args):
    query = select(Instance).where(Instance.user_id == user.id).order_by(Instance.id)
    return _catalog(db,query,args,_instance_summary)


def _catalog(db,query,args,project):
    page = getattr(args,"page",1)
    limit = min(getattr(args,"limit",100),settings.agent_max_list_items)
    offset = (page-1)*limit
    rows = db.scalars(query.offset(offset).limit(limit+1)).all()
    items = [project(row) for row in rows[:limit]]
    if page == 1 and len(rows)<=limit:
        return items
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    more = len(rows)>limit
    return dict(items=items,total=total,page=page,returned=len(items),has_more=more,
                next_page=page+1 if more else None,source="MySQL",limit=limit,
                snapshot="分页非原子快照，数据可能变化")


def get_instance_detail(db, user, args):
    instance, owner = _instance(db, user, args.instance_id)
    detail = {**_instance_summary(instance), **monitoring_service.instance_detail(owner, instance)}
    return monitoring_service.result('instance', str(instance.id), detail, source='mysql,kubernetes')


def get_instance_logs(db, user, args):
    instance, owner = _instance(db, user, args.instance_id)
    return monitoring_service.instance_diagnostics(owner, instance, 'logs', args.tail_lines)


def _snapshot(snapshot, kind, name):
    data = {key: value for key, value in snapshot.items()
            if key not in {'namespaces', 'status', 'source', 'collected_at', 'warnings', 'sources'}}
    fields = ('name', 'namespace', 'phase', 'ready', 'reason', 'node_name', 'restart_count',
              'cpu_usage_millicores', 'memory_usage_bytes', 'cpu_usage_percent', 'memory_usage_percent')
    for key in ('pods', 'nodes', 'abnormal_pods'):
        if key in data:
            if len(data[key])>10:
                data["truncated"] = True
                data.setdefault("scope",{})[key] = dict(returned=10,omitted_from_batch=len(data[key])-10)
            data[key] = [{k: row[k] for k in fields if k in row} for row in data[key][:10]]
    return {**{key: snapshot.get(key) for key in ('status', 'source', 'sources', 'collected_at', 'warnings')},
            'resource': {'type': kind, 'name': name}, 'data': data}


def get_my_workspace(db, user, args):
    return _snapshot(monitoring_service.workspace(user, db=db), 'workspace', user.namespace_name)


def _summary(history):
    if not history.get('data'):
        return history
    summary = {}
    for name, item in history['data']['series'].items():
        values = item['values']
        valid = [v for v in values if v is not None]
        stats = {'unit': item['unit'], 'status': item['status'], 'points': len(valid)}
        if valid:
            peak = max(valid)
            stats.update(latest=values[-1], first=valid[0], average=round(sum(valid) / len(valid), 4),
                         peak=peak, peak_at=history['data']['timestamps'][values.index(peak)])
        summary[name] = stats
    return {**history, 'data': summary}


def get_my_instance_metrics(db, user, args):
    return _summary(monitoring_service.workspace_history(db, user, args.time_range, args.instance_id))


def get_node_metrics_history(db, user, args):
    return _summary(monitoring_service.node_history(args.time_range, args.node_name))


def get_cluster_metrics_history(db, user, args):
    return _summary(monitoring_service.node_history(args.time_range))


def get_node_events(db, user, args):
    return monitoring_service.node_events(args.node_name)


def get_kubernetes_components_health(db, user, args):
    report = monitoring_service.components_health()
    for row in report['data']:
        if len(row['events'])>2 or len(row['pods'])>5:
            report['truncated'] = True
        row['events'] = row['events'][:2]
        row['pods'] = [{**{k: v for k, v in p.items() if k != 'containers'},
                        'containers': [c['name'] for c in p['containers']]}
                       for p in sorted(row['pods'], key=lambda p: p['ready'])[:5]]
    report['data'].sort(key=lambda r: r['healthy'] is True)
    return report


def get_kubernetes_component_logs(db, user, args):
    return monitoring_service.admin_pod('kube-system', args.pod_name, 'logs', component=True,
                                        container=args.container, tail_lines=args.tail_lines)


def get_prometheus_targets_health(db, user, args):
    report = monitoring_service.targets_health()
    if report['data']:
        bad = [t for t in report['data']['items'] if t['health'] != 'up']
        report['data'].update(items=bad[:12],unhealthy_count=len(bad),truncated=len(bad)>12)
    return report


def _quota(db, user_id):
    quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)).first()
    if quota is None:
        raise ValueError('quota not found')
    return serialize_user_quota(quota)


def get_my_resource_quota(db, user, args):
    return _quota(db, user.id)


def list_available_images(db, user, args):
    prefix = settings.registry_image_prefix.rstrip('/') + '/' + settings.registry_repository_prefix.strip('/') + '/'
    query = select(ContainerImage).where(ContainerImage.is_active.is_(True),
        ContainerImage.image_ref.startswith(prefix, autoescape=True)).order_by(ContainerImage.id)
    return _catalog(db, query, args, lambda image: {'id': image.id, 'display_name': image.display_name, 'description': image.description,
             'image_ref': image.image_ref, 'ssh_supported': image.ssh_supported})


def get_instance_options(db, user, args):
    bounds = resource_bounds(settings)
    return {'presets_description': '预设规格仅供快捷选择，允许在 resource_ranges 范围内使用任意整数。',
            'presets': {'cpu_millicores': [v for v in CPU_OPTIONS_MILLICORES if v <= settings.instance_max_cpu_millicores],
                        'memory_mib': [v for v in MEMORY_OPTIONS_MIB if v <= settings.instance_max_memory_mib],
                        'storage_gib': [v for v in STORAGE_OPTIONS_GIB if v <= settings.instance_max_storage_gib]},
            'resource_ranges': {key: {'min': bounds[key][0], 'max': bounds[key][1], 'unit': unit}
                                for key, unit in [('cpu_millicores', 'm'), ('memory_mib', 'MiB'), ('storage_gib', 'GiB')]},
            'namespace_quota': {'pods': settings.user_namespace_quota_pods,
                                'persistentvolumeclaims': settings.user_namespace_quota_pvcs}}


def get_cluster_overview(db, user, args):
    return _snapshot(monitoring_service.overview(db.scalars(select(User)).all()), 'cluster', 'cluster')


def get_node_detail(db, user, args):
    return _snapshot(monitoring_service.node_detail(args.node_name), 'node', args.node_name)


def list_cluster_pods(db, user, args):
    return monitoring_service.cluster_pods(args.limit)


def get_namespace_detail(db, user, args):
    snapshot = monitoring_service.workspace(SimpleNamespace(username=None, namespace_status=None), namespace=args.namespace)
    return _snapshot(snapshot, 'namespace', args.namespace)


def get_user_resource_quota(db, user, args):
    return _quota(db, args.user_id)


def get_pod_events(db, user, args):
    if isinstance(args, AdminEventInput) and args.namespace is not None:
        if not _is_admin(user):
            raise PermissionError('admin required')
        return monitoring_service.admin_pod(args.namespace, args.pod_name, 'events')
    instance, owner = _instance(db, user, args.instance_id)
    return monitoring_service.instance_diagnostics(owner, instance, 'events')


def _write_requires_workflow(db, user, args):
    raise PermissionError('write tools require the approval workflow')



def get_platform_user_count(db, user, args):
    from datetime import datetime, timezone
    if user.status != 'active' or not _is_admin(user):
        raise PermissionError('admin required')
    count = db.scalar(select(func.count()).select_from(User))
    return {'total': count, 'source': 'mysql', 'collected_at': datetime.now(timezone.utc).isoformat()}


def build_registry(*, enable_writes=False, catalog=False):
    registry = ToolRegistry()
    entries = [
        ('get_platform_user_count', '查询平台注册用户总数，包含全部用户状态', EmptyInput, get_platform_user_count, True),
        ('list_my_instances', '查询我的实例', CatalogInput, list_my_instances, False),
        ('get_instance_detail', '查询实例详情', InstanceInput, get_instance_detail, False),
        ('get_instance_logs', '查询实例日志', LogInput, get_instance_logs, False),
        ('get_my_workspace', '查询我的工作空间', EmptyInput, get_my_workspace, False),
        ('get_my_resource_quota', '查询我的资源配额', EmptyInput, get_my_resource_quota, False),
        ('list_available_images', '查询可用镜像', CatalogInput, list_available_images, False),
        ('get_instance_options', '查询可用实例规格', EmptyInput, get_instance_options, False),
        ('get_cluster_overview', '查询集群概览', EmptyInput, get_cluster_overview, True),
        ('get_node_detail', '查询节点详情', NodeInput, get_node_detail, True),
        ('list_cluster_pods', '查询集群 Pod', PodListInput, list_cluster_pods, True),
        ('get_namespace_detail', '查询命名空间', NamespaceInput, get_namespace_detail, True),
        ('get_user_resource_quota', '查询用户配额', UserInput, get_user_resource_quota, True),
        ('get_my_instance_metrics', '查询本人实例 CPU、内存、限流及重启趋势', InstanceHistoryInput, get_my_instance_metrics, False),
        ('get_node_metrics_history', '查询节点 CPU、内存、根分区、磁盘 IO 和网络趋势', NodeHistoryInput, get_node_metrics_history, True),
        ('get_cluster_metrics_history', '查询集群资源使用趋势', HistoryInput, get_cluster_metrics_history, True),
        ('get_node_events', '查询节点事件', NodeInput, get_node_events, True),
        ('get_kubernetes_components_health', '检查 Kubernetes 系统组件健康和副本', EmptyInput, get_kubernetes_components_health, True),
        ('get_kubernetes_component_logs', '查询 kube-system 系统组件容器日志', ComponentLogInput, get_kubernetes_component_logs, True),
        ('get_prometheus_targets_health', '检查 Prometheus 采集目标状态', EmptyInput, get_prometheus_targets_health, True),
        ('get_pod_events', '查询实例 Pod 事件', InstanceInput, get_pod_events, False),
    ]
    for name, description, schema, handler, admin_only in entries:
        registry.register(Tool(name, description, schema, handler,
            frozenset({'admin'} if admin_only else {'user', 'admin'}), resource_scope='cluster' if admin_only else 'own',
            admin_input_schema=AdminEventInput if name == 'get_pod_events' else None))
    registry.register(Tool('plan_instance_operations', '按用户顺序一次申请 1 至 5 项本人实例操作。先查询真实 ID，每项独立审批。',
        OperationPlanInput, _write_requires_workflow, frozenset({'user', 'admin'}),
        enabled=enable_writes, risk_level='write', requires_approval=True))
    for name, description, schema in [
        ('create_instance', '创建自己的实例，需要确认', InstanceCreate),
        ('start_instance', '启动自己的实例，需要确认', InstanceInput),
        ('stop_instance', '停止自己的实例，需要确认', InstanceInput),
        ('restart_instance', '重启自己的实例，需要确认', InstanceInput),
        ('delete_instance', '删除自己的实例及其数据，需要确认', InstanceInput),
    ]:
        registry.register(Tool(name, description, schema, _write_requires_workflow, frozenset({'user', 'admin'}),
            internal=True, enabled=enable_writes, risk_level='write', requires_approval=True))
    if settings.image_build_enabled or catalog:
        from app.agent.tools.image_build import register
        register(registry, EmptyInput, _write_requires_workflow, enable_writes, enabled=settings.image_build_enabled)
    from app.agent.tools.knowledge import register as register_knowledge
    register_knowledge(registry, catalog=catalog)
    from app.agent.tools.platform_ops import register as register_platform_ops
    register_platform_ops(registry, Input)
    from .logs import register as register_logs
    register_logs(registry)
    from app.schemas.platform_action import WRITES, scope, approval_only
    for name, (_, schema, description) in WRITES.items():
        registry.register(Tool(name, description, schema, approval_only, frozenset({'admin'}),
            resource_scope=scope(name), risk_level='write', requires_approval=True, enabled=enable_writes))
    return registry
