import base64
import ipaddress
from types import SimpleNamespace
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from kubernetes import client
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.api.auth_dependencies import authenticated_user
from app.core.config import settings
from app.core.instance_options import CPU_OPTIONS_MILLICORES, MEMORY_OPTIONS_MIB, STORAGE_OPTIONS_GIB, resource_bounds
from app.core.validation import RESERVED_USERNAMES, validate_username
from app.db.dependencies import get_db
from app.models import ContainerImage, Instance, User
from app.schemas.instance import InstanceCreate, InstanceRecreate
from app.services.instance_service import CreationError, create_resources, ensure_protection, instance_runtime, make_instance_clients
from app.services.instance_lifecycle import (instance_pods, verify_ownership, scale_instance, restart_instance,
    OwnershipError, WorkloadNotFound, read_optional)
from app.services.instance_reconciler import utcnow, pod_ready
from app.services.ssh_service import allowed_cidrs
from app.services.instance_application_service import (_owned_locked, _set_lifecycle, delete_instance_intent,
    create_instance_intent, provision_created_instance)
from app.services.operation_service import record_ui_intent, OperationConflict
from app.services.ui_audit import audit_ui_operation
from app.services.resource_quota_service import (QuotaError, check_synced, get_user_quota_snapshot,
    lock_user_quota, reserve_instance_resources)
from datetime import timezone

router = APIRouter(prefix='/instances')

# 禁止在实例相关接口中指定工作空间或用户参数，以防止越权访问。
_FORBIDDEN_QUERY = {'namespace', 'namespace_name', 'owner_user_id', 'user_id'}

# 拒绝包含禁止查询参数的请求
def reject_namespace_query(request: Request):
    if _FORBIDDEN_QUERY.intersection(request.query_params):
        raise HTTPException(status_code=422, detail='不允许指定工作空间或用户')

# 返回实例规格选项，包括 CPU、内存和存储的可选值，并根据系统配置限制最大值。
def options(): 
    return {'cpu_millicores': [v for v in CPU_OPTIONS_MILLICORES if v <= settings.instance_max_cpu_millicores], 
            'memory_mib': [v for v in MEMORY_OPTIONS_MIB if v <= settings.instance_max_memory_mib],
            'storage_gib': [v for v in STORAGE_OPTIONS_GIB if v <= settings.instance_max_storage_gib]}


@router.get('/options', dependencies=[Depends(reject_namespace_query)])
def instance_options(user: User = Depends(authenticated_user)):
    bounds = resource_bounds(settings)
    return {**options(), 'minimums': {key: value[0] for key, value in bounds.items()},
            'limits': {key: value[1] for key, value in bounds.items()},
            'namespace_quota': {'pods': settings.user_namespace_quota_pods,
                                'persistentvolumeclaims': settings.user_namespace_quota_pvcs},
            'log_max_tail_lines': settings.instance_log_max_tail_lines}


def instance_info(instance, runtime=None):
    return {'id': instance.id, 'name': instance.name, 'image_id': instance.image_id,
            'image_name': instance.image.display_name, 'image_ref': instance.image_ref,
            'cpu_millicores': instance.cpu_millicores, 'memory_mib': instance.memory_mib,
            'storage_gib': instance.storage_gib, 'creation_status': instance.creation_status,
            'desired_state': instance.desired_state, 'operation_status': instance.operation_status, 'cleanup_action': instance.cleanup_action,
            'operation_error_code': instance.operation_error_code,
            'failure_code': instance.failure_code, 'created_at': instance.created_at,
            'ssh_enabled': bool(getattr(instance, 'ssh_enabled', False)),
            **(runtime or {'pod_name': None, 'pod_phase': 'Unknown', 'pod_ready': False, 'pod_created_at': None,
                            'deployment_replicas': None, 'pvc_status': None, 'node_name': None,
                            'restart_count': 0, 'container_waiting_reason': None, 'container_terminated_reason': None})}


def _quota_error(error):
    return HTTPException(status_code=409, detail={'code': error.code, 'message': error.message})


def _quota_preflight(db, user):
    identity = SimpleNamespace(id=user.id, username=user.username, namespace_name=user.namespace_name,
                               namespace_status=user.namespace_status)
    try:
        snapshot = get_user_quota_snapshot(db, identity.id)
        check_synced(snapshot)
    except QuotaError as error:
        raise _quota_error(error) from None
    # Release the read transaction before making Kubernetes calls.
    db.rollback()
    try:
        core, apps = make_instance_clients()
        ensure_protection(core, identity.namespace_name, snapshot)
    except CreationError as error:
        if error.code in ('resource_quota_mismatch', 'namespace_protection_missing'):
            try:
                quota = lock_user_quota(db, identity.id)
            except QuotaError as quota_error:
                db.rollback()
                raise _quota_error(quota_error) from None
            if quota.quota_version == snapshot.quota_version:
                quota.k8s_sync_status = 'pending'
                quota.k8s_sync_error_code = 'k8s_quota_mismatch'
            db.commit()
            raise HTTPException(status_code=409, detail={'code': 'resource_quota_sync_pending', 'message': '资源配额正在同步'}) from None
        raise HTTPException(status_code=error.status, detail='Kubernetes API 暂不可用') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None
    return identity, snapshot, core, apps


def _lock_verified_quota(db, user_id, snapshot):
    quota = lock_user_quota(db, user_id)
    check_synced(quota)
    if quota.quota_version != snapshot.quota_version:
        raise QuotaError('resource_quota_sync_pending', '资源配额已变化，请稍后重试')
    return quota


@router.post('', status_code=201, dependencies=[Depends(reject_namespace_query)])
@audit_ui_operation('create')
def create_instance(body: InstanceCreate, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    if body.ssh_enabled:
        try:
            allowed_cidrs(settings.ssh_allowed_cidrs)
        except ValueError:
            raise HTTPException(status_code=409, detail='SSH 可信客户端网段未正确配置') from None
    if user.namespace_status != 'ready':
        raise HTTPException(status_code=409, detail='工作空间尚未就绪')
    try:
        validate_username(user.namespace_name)
        if user.namespace_name != user.username or user.namespace_name in RESERVED_USERNAMES:
            raise ValueError('invalid workspace')
    except ValueError:
        raise HTTPException(status_code=409, detail='工作空间配置无效，请联系管理员') from None
    bounds = resource_bounds(settings)
    if any(not bounds[key][0] <= value <= bounds[key][1] for key, value in [('cpu_millicores', body.cpu_millicores),
            ('memory_mib', body.memory_mib), ('storage_gib', body.storage_gib)]):
        raise HTTPException(status_code=422, detail='实例规格不在允许范围内')
    try:
        user, quota_snapshot, core, apps = _quota_preflight(db, user)
        quota = _lock_verified_quota(db, user.id, quota_snapshot)
    except QuotaError as error:
        db.rollback()
        raise _quota_error(error) from None
    image = db.get(ContainerImage, body.image_id, with_for_update=True)
    if image is None or not image.is_active:
        db.rollback()
        raise HTTPException(status_code=404, detail='镜像不存在或不可用')
    if body.ssh_enabled and not image.ssh_supported:
        db.rollback()
        raise HTTPException(status_code=422, detail='该镜像不支持 SSH')
    try:
        instance_id, image_snapshot = create_instance_intent(db, user, body, quota, image)
    except QuotaError as error:
        db.rollback()
        raise _quota_error(error) from None
    except (IntegrityError, OperationConflict):
        db.rollback()
        raise HTTPException(status_code=409, detail='实例名称已存在或资源正在操作') from None
    instance = provision_created_instance(db, user, instance_id, image_snapshot, core, apps,
                                          create_fn=create_resources)
    return instance_info(instance)


def _runtimes(user, instances):
    if not instances:
        return {}
    try:
        core, apps = make_instance_clients()
        selector = f'mini-paas.io/managed-by=mini-paas,mini-paas.io/user-id={user.id}'
        deployments = apps.list_namespaced_deployment(user.namespace_name, label_selector=selector, _request_timeout=8).items
        pods = core.list_namespaced_pod(user.namespace_name, label_selector=selector, _request_timeout=8).items
        pvcs = core.list_namespaced_persistent_volume_claim(user.namespace_name, label_selector=selector, _request_timeout=8).items
        result = {}
        for item in instances:
            deployment = next((d for d in deployments if d.metadata.name == item.deployment_name and
                (d.metadata.labels or {}).get('mini-paas.io/instance-id') == str(item.id)), None)
            pvc = next((p for p in pvcs if p.metadata.name == item.pvc_name and
                (p.metadata.labels or {}).get('mini-paas.io/instance-id') == str(item.id)), None)
            result[item.id] = {**instance_runtime(item, pods if deployment else []),
                'deployment_replicas': deployment.spec.replicas if deployment else None,
                'pvc_status': pvc.status.phase if pvc and pvc.status else None}
        return result
    except Exception:
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None


@router.get('', dependencies=[Depends(reject_namespace_query)])
def list_instances(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    instances = db.scalars(select(Instance).options(selectinload(Instance.image)).where(Instance.user_id == user.id)
                           .order_by(Instance.created_at.desc(), Instance.id.desc())).all()
    runtimes = _runtimes(user, instances)
    return [instance_info(item, runtimes.get(item.id)) for item in instances]


@router.get('/{instance_id}', dependencies=[Depends(reject_namespace_query)])
def get_instance(instance_id: int, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    instance = db.scalars(select(Instance).options(selectinload(Instance.image)).where(
        Instance.id == instance_id, Instance.user_id == user.id)).first()
    if instance is None:
        raise HTTPException(status_code=404, detail='实例不存在')
    return instance_info(instance, _runtimes(user, [instance]).get(instance.id))


@router.get('/{instance_id}/ssh', dependencies=[Depends(reject_namespace_query)])
def ssh_connection(instance_id: int, response: Response, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    response.headers['Cache-Control'] = 'no-store'
    instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user.id)).first()
    if instance is None:
        raise HTTPException(status_code=404, detail='实例不存在')
    if not instance.ssh_enabled or instance.creation_status != 'created' or instance.desired_state != 'running' or instance.operation_status != 'idle':
        raise HTTPException(status_code=409, detail='SSH 当前不可连接')
    try:
        core, _ = make_instance_clients()
        pods = [pod for pod in instance_pods(core, user, instance) if pod.status.phase == 'Running' and pod_ready(pod) and pod.spec.node_name]
        if len(pods) != 1:
            raise HTTPException(status_code=409, detail='SSH 实例尚未就绪')
        pod = pods[0]
        verify_ownership(pod, user, instance)
        name = f'mp-{instance.id}-ssh'
        service = read_optional(core.read_namespaced_service, name, user.namespace_name)
        secret = read_optional(core.read_namespaced_secret, name, user.namespace_name)
        policy = read_optional(client.NetworkingV1Api().read_namespaced_network_policy, name + '-ingress', user.namespace_name)
        if service is None or secret is None or policy is None:
            raise HTTPException(status_code=409, detail='SSH 资源缺失')
        verify_ownership(service, user, instance)
        verify_ownership(secret, user, instance)
        verify_ownership(policy, user, instance)
        expected = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
                    'mini-paas.io/user-id': str(user.id), 'mini-paas.io/instance-id': str(instance.id)}
        if service.spec.type != 'NodePort' or service.spec.external_traffic_policy != 'Local' or service.spec.selector != expected:
            raise HTTPException(status_code=409, detail='SSH 服务配置异常')
        port = next((p.node_port for p in service.spec.ports if p.name == 'ssh' and p.port == 22 and p.node_port), None)
        node = core.read_node(pod.spec.node_name, _request_timeout=8)
        host = next((a.address for a in node.status.addresses if a.type == 'InternalIP'), None)
        if not host or not port:
            raise HTTPException(status_code=409, detail='SSH 地址尚不可用')
        host = str(ipaddress.ip_address(host))
        password = base64.b64decode(secret.data['SSH_PASSWORD'], validate=True).decode('utf-8')
        command_host = f'[{host}]' if ':' in host else host
        return {'enabled': True, 'host': host, 'port': port, 'username': 'developer', 'password': password,
                'command': f'ssh -p {port} developer@{command_host}'}
    except HTTPException:
        raise
    except OwnershipError:
        raise HTTPException(status_code=409, detail='SSH 资源归属异常') from None
    except Exception:
        raise HTTPException(status_code=503, detail='SSH 连接信息暂不可用') from None


@router.post('/{instance_id}/start', status_code=202, dependencies=[Depends(reject_namespace_query)])
@audit_ui_operation('start')
def start_instance(instance_id: int, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return _set_lifecycle(instance_id, 'start', user, db)


@router.post('/{instance_id}/stop', status_code=202, dependencies=[Depends(reject_namespace_query)])
@audit_ui_operation('stop')
def stop_instance(instance_id: int, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return _set_lifecycle(instance_id, 'stop', user, db)


@router.post('/{instance_id}/restart', status_code=202, dependencies=[Depends(reject_namespace_query)])
@audit_ui_operation('restart')
def restart_instance_api(instance_id: int, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return _set_lifecycle(instance_id, 'restart', user, db)


@router.delete('/{instance_id}', status_code=202, dependencies=[Depends(reject_namespace_query)])
@audit_ui_operation('delete')
def delete_instance(instance_id: int, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return delete_instance_intent(instance_id, user, db)


@router.get('/{instance_id}/logs', dependencies=[Depends(reject_namespace_query)])
def instance_logs(instance_id: int, tail_lines: int = 200, user: User = Depends(authenticated_user),
                  db: Session = Depends(get_db)):
    if not 1 <= tail_lines <= settings.instance_log_max_tail_lines:
        raise HTTPException(status_code=422, detail='日志行数超出范围')
    instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user.id)).first()
    if instance is None:
        raise HTTPException(status_code=404, detail='实例不存在')
    try:
        core, _ = make_instance_clients()
        pods = instance_pods(core, user, instance)
        if not pods:
            raise HTTPException(status_code=409, detail='当前没有可读取日志的 Pod')
        pod = max(pods, key=lambda item: str(item.metadata.creation_timestamp or ''))
        verify_ownership(pod, user, instance)
        logs = core.read_namespaced_pod_log(pod.metadata.name, user.namespace_name, container='workload',
                                            tail_lines=tail_lines, timestamps=True, _request_timeout=8)
        return {'instance_id': instance.id, 'pod_name': pod.metadata.name, 'container_name': 'workload',
                'tail_lines': tail_lines, 'logs': logs}
    except HTTPException:
        raise
    except OwnershipError:
        raise HTTPException(status_code=409, detail='Pod 归属异常') from None
    except Exception:
        raise HTTPException(status_code=503, detail='日志暂不可用') from None


@router.post('/{instance_id}/recreate', status_code=202, dependencies=[Depends(reject_namespace_query)])
@audit_ui_operation('recreate')
def recreate_instance(instance_id: int, body: InstanceRecreate, user: User = Depends(authenticated_user),
                      db: Session = Depends(get_db)):
    if body.ssh_enabled:
        try:
            allowed_cidrs(settings.ssh_allowed_cidrs)
        except ValueError:
            raise HTTPException(status_code=409, detail='SSH 可信客户端网段未正确配置') from None
    instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user.id)).first()
    if instance is None:
        raise HTTPException(status_code=404, detail='实例不存在')
    if instance.creation_status != 'failed' or instance.operation_status != 'idle' or instance.cleanup_action is not None:
        raise HTTPException(status_code=409, detail='上次创建资源仍在清理或状态不允许重建')
    if user.namespace_status != 'ready' or user.namespace_name != user.username or user.namespace_name in RESERVED_USERNAMES:
        raise HTTPException(status_code=409, detail='工作空间未就绪')
    bounds = resource_bounds(settings)
    if any(not bounds[key][0] <= getattr(body, key) <= bounds[key][1] for key in bounds):
        raise HTTPException(status_code=422, detail='实例规格不在允许范围内')
    deployment_name, pvc_name = instance.deployment_name, instance.pvc_name
    try:
        user, quota_snapshot, core, apps = _quota_preflight(db, user)
        identity = SimpleNamespace(id=instance_id, user_id=user.id)
        if (read_optional(apps.read_namespaced_deployment, deployment_name, user.namespace_name)
                or instance_pods(core, user, identity)
                or read_optional(core.read_namespaced_persistent_volume_claim, pvc_name, user.namespace_name)):
            raise HTTPException(status_code=409, detail='上次创建资源仍在清理')
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None
    # All quota-changing instance flows lock quota before instance rows.
    try:
        quota = _lock_verified_quota(db, user.id, quota_snapshot)
    except QuotaError as error:
        db.rollback()
        raise _quota_error(error) from None
    instance = _owned_locked(db, instance_id, user)
    if instance.creation_status != 'failed' or instance.operation_status != 'idle' or instance.cleanup_action is not None:
        db.rollback()
        raise HTTPException(status_code=409, detail='上次创建资源仍在清理或状态不允许重建')
    from app.models import InstanceResourceAllocation
    if db.scalars(select(InstanceResourceAllocation).where(InstanceResourceAllocation.instance_id == instance.id)).first() is not None:
        db.rollback()
        raise HTTPException(status_code=409, detail='上次资源预留尚未释放')
    image = db.get(ContainerImage, body.image_id, with_for_update=True)
    if image is None or not image.is_active:
        db.rollback()
        raise HTTPException(status_code=404, detail='镜像不存在或不可用')
    if body.ssh_enabled and not image.ssh_supported:
        db.rollback()
        raise HTTPException(status_code=422, detail='该镜像不支持 SSH')
    snapshot = SimpleNamespace(image_pull_policy=image.image_pull_policy, startup_command=image.startup_command, startup_args=image.startup_args)
    instance.image_id = image.id
    instance.ssh_enabled = body.ssh_enabled
    instance.ssh_capable_snapshot = bool(getattr(image, 'ssh_supported', False))
    instance.image_ref = image.image_ref
    instance.cpu_millicores = body.cpu_millicores
    instance.memory_mib = body.memory_mib
    instance.storage_gib = body.storage_gib
    instance.creation_status = 'provisioning'
    instance.desired_state = 'running'
    instance.operation_status = 'idle'
    instance.provisioning_started_at = utcnow()
    instance.failure_code = None
    instance.operation_error_code = None
    try:
        reserve_instance_resources(db, quota, instance, body.cpu_millicores, body.memory_mib, body.storage_gib)
        record_ui_intent(db, user, instance, 'recreate', {'instance_id': instance_id, **body.model_dump()})
        db.commit()
    except OperationConflict:
        db.rollback()
        raise HTTPException(status_code=409, detail='实例正在执行其他操作') from None
    except QuotaError as error:
        db.rollback()
        raise _quota_error(error) from None
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='资源预留冲突，请重试') from None
    instance = _owned_locked(db, instance_id, user)
    if instance.creation_status != 'provisioning' or instance.operation_status != 'idle':
        raise HTTPException(status_code=409, detail='实例状态已变化，请刷新')
    try:
        create_resources(user, instance, snapshot, core, apps)
    except Exception as error:
        instance.failure_code = error.code if isinstance(error, CreationError) else 'provisioning_error'
        if isinstance(error, CreationError) and error.code != 'kubernetes_unavailable':
            instance.creation_status = 'failed'
            instance.operation_status = 'cleanup_pending'
            instance.cleanup_action = 'creation_failure'
        db.commit()
        raise HTTPException(status_code=error.status if isinstance(error, CreationError) else 503, detail='重新创建失败，资源清理中') from None
    db.commit()
    return {'message': '重新创建请求已提交'}
