"""Read-only preflight for an agent operation; this never reserves resources."""
from sqlalchemy import func, select

from app.agent.tools.platform import InstanceInput
from app.core.config import settings
from app.core.validation import RESERVED_USERNAMES, validate_username
from app.models import ContainerImage, Instance
from app.schemas.instance import InstanceCreate
from app.services.instance_service import CreationError, ensure_protection, make_instance_clients
from app.services.resource_quota_service import check_synced, get_user_quota_snapshot, lock_user_quota
from app.services.ssh_service import allowed_cidrs
from app.services.operation_service import payload_hash


class PreflightError(Exception):
    def __init__(self, code, message, details=None):
        self.code, self.message, self.details = code, message, details
        super().__init__(code)


def check_operation(db, user, action, arguments):
    if user.status != 'active' or user.namespace_status != 'ready' or user.namespace_name != user.username:
        raise PreflightError('WORKSPACE_UNAVAILABLE', '工作空间未就绪')
    try:
        validate_username(user.namespace_name)
    except ValueError:
        raise PreflightError('WORKSPACE_UNAVAILABLE', '工作空间配置无效') from None
    if user.namespace_name in RESERVED_USERNAMES:
        raise PreflightError('WORKSPACE_UNAVAILABLE', '工作空间配置无效')
    if action == 'create':
        body = InstanceCreate.model_validate(arguments)
        if body.ssh_enabled:
            try:
                allowed_cidrs(settings.ssh_allowed_cidrs)
            except ValueError:
                raise PreflightError('SSH_UNAVAILABLE', 'SSH 可信网段未配置') from None
        image = db.get(ContainerImage, body.image_id)
        prefix = settings.registry_image_prefix.rstrip('/') + '/' + settings.registry_repository_prefix.strip('/') + '/'
        if not image or not image.is_active or not image.image_ref.startswith(prefix):
            raise PreflightError('IMAGE_UNAVAILABLE', '镜像不可用')
        if body.ssh_enabled and not image.ssh_supported:
            raise PreflightError('IMAGE_SSH_UNSUPPORTED', '镜像不支持 SSH')
        if db.scalar(select(Instance.id).where(Instance.user_id == user.id, Instance.name == body.name)) is not None:
            raise PreflightError('NAME_CONFLICT', '实例名称已存在')
        quota = get_user_quota_snapshot(db, user.id)
        check_synced(quota)
        amounts = [('cpu', body.cpu_millicores, quota.cpu_quota_millicores - quota.cpu_allocated_millicores, 'm'),
                   ('memory', body.memory_mib, quota.memory_quota_mib - quota.memory_allocated_mib, 'MiB'),
                   ('storage', body.storage_gib, quota.storage_quota_gib - quota.storage_allocated_gib, 'GiB')]
        missing = [{'resource': name, 'requested': req, 'available': max(available, 0), 'unit': unit}
                   for name, req, available, unit in amounts if req > available]
        count = db.scalar(select(func.count()).select_from(Instance).where(Instance.user_id == user.id))
        limit = min(settings.user_namespace_quota_pods, settings.user_namespace_quota_pvcs)
        if count >= limit:
            missing.append({'resource': 'instances', 'requested': 1, 'available': max(limit - count, 0), 'unit': '个'})
        if missing:
            raise PreflightError('RESOURCE_QUOTA_INSUFFICIENT', '资源配额不足', missing)
        image_hash = payload_hash({'image_ref': image.image_ref, 'ssh_supported': image.ssh_supported,
            'image_pull_policy': image.image_pull_policy, 'startup_command': image.startup_command, 'startup_args': image.startup_args})
        image_preview = {'image_id': image.id, 'image_ref': image.image_ref,
                         'display_name': image.display_name, 'ssh_supported': bool(image.ssh_supported)}
        namespace, user_id = user.namespace_name, user.id
        db.rollback()
        core, _ = make_instance_clients()
        try:
            ensure_protection(core, namespace, quota)
        except CreationError as error:
            if error.code in ('resource_quota_mismatch', 'namespace_protection_missing'):
                current = lock_user_quota(db, user_id)
                if current.quota_version == quota.quota_version:
                    current.k8s_sync_status = 'pending'
                    current.k8s_sync_error_code = 'k8s_quota_mismatch'
                db.commit()
                raise PreflightError('resource_quota_sync_pending', '资源配额或实例限制正在同步') from None
            raise PreflightError(error.code, '工作空间资源保护暂不可用') from None
        return {'arguments': body.model_dump(), 'image_hash': image_hash, 'quota_version': quota.quota_version,
                'image_preview': image_preview,
                'resource_name': body.name, 'namespace': namespace}
    if action not in ('start', 'stop', 'restart', 'delete'):
        raise PreflightError('INVALID_ACTION', '操作不可用')
    body = InstanceInput.model_validate(arguments)
    instance = db.scalars(select(Instance).where(Instance.id == body.instance_id, Instance.user_id == user.id)).first()
    if instance is None:
        raise PreflightError('NOT_FOUND', '实例不存在')
    if instance.operation_status != 'idle' or instance.active_operation_id:
        raise PreflightError('INSTANCE_BUSY', '实例正在执行其他操作')
    if action != 'delete' and instance.creation_status != 'created':
        raise PreflightError('INSTANCE_NOT_READY', '实例尚未完成创建')
    if action == 'restart' and instance.desired_state != 'running':
        raise PreflightError('INSTANCE_NOT_RUNNING', '已停止的实例不能重启')
    return {'arguments': body.model_dump(), 'resource_name': instance.name, 'namespace': user.namespace_name,
            'instance_state': {'id': instance.id, 'creation_status': instance.creation_status,
                               'desired_state': instance.desired_state, 'operation_status': instance.operation_status}}
