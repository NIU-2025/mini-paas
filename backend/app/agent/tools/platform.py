import re
from types import SimpleNamespace
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from app.models import ContainerImage, Instance, User, UserResourceQuota
from app.services import monitoring_service
from app.services.instance_lifecycle import instance_pods, verify_ownership
from app.services.instance_service import make_instance_clients, instance_runtime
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


class InstanceInput(Input):
    instance_id: int = Field(gt=0)


class LogInput(InstanceInput):
    tail_lines: int = Field(default=100, ge=1, le=500)


class NodeInput(Input):
    node_name: Name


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
    return [_instance_summary(item) for item in db.scalars(select(Instance).where(Instance.user_id == user.id).limit(100)).all()]


def get_instance_detail(db, user, args):
    instance, owner = _instance(db, user, args.instance_id)
    core, _ = make_instance_clients()
    pods = instance_pods(core, owner, instance)
    for pod in pods:
        verify_ownership(pod, owner, instance)
    return {**_instance_summary(instance), **instance_runtime(instance, pods)}


def _redact(text):
    text = re.sub(r'(?i)bearer\s+[^\s,;"\']+', 'Bearer [REDACTED]', text)
    text = re.sub(r"""(?i)(["']?(?:password|passwd|token|secret|api[_-]?key|authorization)["']?\s*[=:]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)""", r'\1[REDACTED]', text)
    return text[:12000]


def get_instance_logs(db, user, args):
    instance, owner = _instance(db, user, args.instance_id)
    core, _ = make_instance_clients()
    pods = instance_pods(core, owner, instance)
    if not pods:
        raise ValueError('no pod')
    pod = max(pods, key=lambda item: str(item.metadata.creation_timestamp or ''))
    verify_ownership(pod, owner, instance)
    logs = core.read_namespaced_pod_log(pod.metadata.name, owner.namespace_name, container='workload',
                                       tail_lines=args.tail_lines, timestamps=True, _request_timeout=8)
    return {'instance_id': instance.id, 'pod_name': pod.metadata.name, 'logs': _redact(logs)}


def get_my_workspace(db, user, args):
    return monitoring_service.workspace(user)


def _quota(db, user_id):
    quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)).first()
    if quota is None:
        raise ValueError('quota not found')
    return serialize_user_quota(quota)


def get_my_resource_quota(db, user, args):
    return _quota(db, user.id)


def list_available_images(db, user, args):
    prefix = settings.registry_image_prefix.rstrip('/') + '/' + settings.registry_repository_prefix.strip('/') + '/'
    images = db.scalars(select(ContainerImage).where(ContainerImage.is_active.is_(True),
        ContainerImage.image_ref.startswith(prefix, autoescape=True)).limit(100)).all()
    return [{'id': image.id, 'display_name': image.display_name, 'description': image.description,
             'image_ref': image.image_ref, 'ssh_supported': image.ssh_supported} for image in images]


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
    return monitoring_service.overview(db.scalars(select(User)).all())


def get_node_detail(db, user, args):
    return monitoring_service.node_detail(args.node_name)


def list_cluster_pods(db, user, args):
    core, _ = monitoring_service.clients()
    pods = core.list_pod_for_all_namespaces(limit=args.limit, _request_timeout=8)
    return {'items': [{'name': p.metadata.name, 'namespace': p.metadata.namespace,
                       'phase': p.status.phase, 'node_name': p.spec.node_name} for p in pods.items],
            'truncated': bool(pods.metadata and pods.metadata._continue)}


def get_namespace_detail(db, user, args):
    return monitoring_service.workspace(SimpleNamespace(username=None, namespace_status=None), namespace=args.namespace)


def get_user_resource_quota(db, user, args):
    return _quota(db, args.user_id)


def get_pod_events(db, user, args):
    if isinstance(args, AdminEventInput) and args.namespace is not None:
        if not _is_admin(user):
            raise PermissionError('admin required')
        core, _ = make_instance_clients()
        pod = core.read_namespaced_pod(args.pod_name, args.namespace, _request_timeout=8)
        result = core.list_namespaced_event(args.namespace, field_selector=f'involvedObject.uid={pod.metadata.uid}',
                                            limit=50, _request_timeout=8)
        return [{'pod': pod.metadata.name, 'reason': event.reason, 'type': event.type,
                 'message': _redact(event.message or '')[:1000]} for event in result.items]
    instance, owner = _instance(db, user, args.instance_id)
    core, _ = make_instance_clients()
    pods = instance_pods(core, owner, instance)
    events = []
    for pod in pods[:10]:
        verify_ownership(pod, owner, instance)
        result = core.list_namespaced_event(owner.namespace_name, field_selector=f'involvedObject.uid={pod.metadata.uid}',
                                            limit=50, _request_timeout=8)
        events.extend({'pod': pod.metadata.name, 'reason': event.reason, 'type': event.type,
                       'message': _redact(event.message or '')[:1000]} for event in result.items)
    return events[:100]


def _write_requires_workflow(db, user, args):
    raise PermissionError('write tools require the approval workflow')


def build_registry(*, enable_writes=False):
    registry = ToolRegistry()
    entries = [
        ('list_my_instances', '查询我的实例', EmptyInput, list_my_instances, False),
        ('get_instance_detail', '查询实例详情', InstanceInput, get_instance_detail, False),
        ('get_instance_logs', '查询实例日志', LogInput, get_instance_logs, False),
        ('get_my_workspace', '查询我的工作空间', EmptyInput, get_my_workspace, False),
        ('get_my_resource_quota', '查询我的资源配额', EmptyInput, get_my_resource_quota, False),
        ('list_available_images', '查询可用镜像', EmptyInput, list_available_images, False),
        ('get_instance_options', '查询可用实例规格', EmptyInput, get_instance_options, False),
        ('get_cluster_overview', '查询集群概览', EmptyInput, get_cluster_overview, True),
        ('get_node_detail', '查询节点详情', NodeInput, get_node_detail, True),
        ('list_cluster_pods', '查询集群 Pod', PodListInput, list_cluster_pods, True),
        ('get_namespace_detail', '查询命名空间', NamespaceInput, get_namespace_detail, True),
        ('get_user_resource_quota', '查询用户配额', UserInput, get_user_resource_quota, True),
        ('get_pod_events', '查询实例 Pod 事件', InstanceInput, get_pod_events, False),
    ]
    for name, description, schema, handler, admin_only in entries:
        registry.register(Tool(name, description, schema, handler,
            frozenset({'admin'} if admin_only else {'user', 'admin'}), resource_scope='cluster' if admin_only else 'own',
            admin_input_schema=AdminEventInput if name == 'get_pod_events' else None))
    for name, description, schema in [
        ('create_instance', '创建自己的实例，需要确认', InstanceCreate),
        ('start_instance', '启动自己的实例，需要确认', InstanceInput),
        ('stop_instance', '停止自己的实例，需要确认', InstanceInput),
        ('restart_instance', '重启自己的实例，需要确认', InstanceInput),
        ('delete_instance', '删除自己的实例及其数据，需要确认', InstanceInput),
    ]:
        registry.register(Tool(name, description, schema, _write_requires_workflow, frozenset({'user', 'admin'}),
            enabled=enable_writes, risk_level='write', requires_approval=True))
    return registry
