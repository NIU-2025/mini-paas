from types import SimpleNamespace
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from app.api.auth_dependencies import authenticated_user
from app.core.config import settings
from app.core.instance_options import CPU_OPTIONS_MILLICORES, MEMORY_OPTIONS_MIB, STORAGE_OPTIONS_GIB, resource_bounds
from app.core.validation import RESERVED_USERNAMES, validate_username
from app.db.dependencies import get_db
from app.models import ContainerImage, Instance, User
from app.schemas.instance import InstanceCreate
from app.services.instance_service import CreationError, create_resources, ensure_protection, instance_runtime, make_instance_clients

router = APIRouter(prefix='/instances')
_FORBIDDEN_QUERY = {'namespace', 'namespace_name', 'owner_user_id', 'user_id'}


def reject_namespace_query(request: Request):
    if _FORBIDDEN_QUERY.intersection(request.query_params):
        raise HTTPException(status_code=422, detail='不允许指定工作空间或用户')


def options():
    return {'cpu_millicores': [v for v in CPU_OPTIONS_MILLICORES if v <= settings.instance_max_cpu_millicores],
            'memory_mib': [v for v in MEMORY_OPTIONS_MIB if v <= settings.instance_max_memory_mib],
            'storage_gib': [v for v in STORAGE_OPTIONS_GIB if v <= settings.instance_max_storage_gib]}


@router.get('/options', dependencies=[Depends(reject_namespace_query)])
def instance_options(user: User = Depends(authenticated_user)):
    bounds = resource_bounds(settings)
    return {**options(), 'minimums': {key: value[0] for key, value in bounds.items()},
            'limits': {key: value[1] for key, value in bounds.items()},
            'namespace_quota': {'cpu': settings.user_namespace_quota_cpu, 'memory': settings.user_namespace_quota_memory,
                                'storage': settings.user_namespace_quota_storage, 'pods': settings.user_namespace_quota_pods,
                                'persistentvolumeclaims': settings.user_namespace_quota_pvcs}}


def instance_info(instance, runtime=None):
    return {'id': instance.id, 'name': instance.name, 'image_id': instance.image_id,
            'image_name': instance.image.display_name, 'image_ref': instance.image_ref,
            'cpu_millicores': instance.cpu_millicores, 'memory_mib': instance.memory_mib,
            'storage_gib': instance.storage_gib, 'creation_status': instance.creation_status,
            'failure_code': instance.failure_code, 'created_at': instance.created_at,
            **(runtime or {'pod_name': None, 'pod_phase': 'Unknown', 'pod_ready': False, 'node_name': None,
                            'restart_count': 0, 'container_waiting_reason': None, 'container_terminated_reason': None})}


@router.post('', status_code=201, dependencies=[Depends(reject_namespace_query)])
def create_instance(body: InstanceCreate, user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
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
    # Serialize creation against administrative image disable/edit until snapshot commit.
    image = db.get(ContainerImage, body.image_id, with_for_update=True)
    if image is None or not image.is_active:
        raise HTTPException(status_code=404, detail='镜像不存在或不可用')
    if db.scalar(select(Instance.id).where(Instance.user_id == user.id, Instance.name == body.name)) is not None:
        raise HTTPException(status_code=409, detail='实例名称已存在')
    try:
        core, apps = make_instance_clients()
        ensure_protection(core, user.namespace_name)
    except CreationError as error:
        raise HTTPException(status_code=error.status, detail='工作空间资源保护未就绪' if error.code == 'namespace_protection_missing' else 'Kubernetes API 暂不可用') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None
    # Snapshot administrator-controlled execution settings before the transaction ends.
    image_snapshot = SimpleNamespace(image_pull_policy=image.image_pull_policy,
        startup_command=image.startup_command, startup_args=image.startup_args)
    temporary = uuid4().hex
    instance = Instance(user_id=user.id, image_id=image.id, name=body.name, image_ref=image.image_ref,
        cpu_millicores=body.cpu_millicores, memory_mib=body.memory_mib, storage_gib=body.storage_gib,
        deployment_name=f'tmp-{temporary}', pvc_name=f'tmp-{temporary}-pvc', creation_status='provisioning')
    db.add(instance)
    try:
        db.flush()
        instance.deployment_name = f'mp-{instance.id}'
        instance.pvc_name = f'mp-{instance.id}-workspace'
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='实例名称已存在') from None
    try:
        create_resources(user, instance, image_snapshot, core, apps)
    except CreationError as error:
        instance.creation_status = 'failed'
        instance.failure_code = error.code
        db.commit()
        message = '资源额度不足' if error.code == 'quota_exceeded' else ('资源名称冲突' if error.status == 409 else 'Kubernetes API 暂不可用')
        raise HTTPException(status_code=error.status, detail=message) from None
    except Exception:
        instance.creation_status = 'failed'
        instance.failure_code = 'provisioning_error'
        db.commit()
        raise HTTPException(status_code=503, detail='实例创建暂不可用') from None
    instance.creation_status = 'created'
    db.commit()
    return instance_info(instance)


def _runtimes(user, instances):
    if not instances:
        return {}
    try:
        core, apps = make_instance_clients()
        selector = f'mini-paas.io/managed-by=mini-paas,mini-paas.io/user-id={user.id}'
        deployments = apps.list_namespaced_deployment(user.namespace_name, label_selector=selector, _request_timeout=8).items
        pods = core.list_namespaced_pod(user.namespace_name, label_selector=selector, _request_timeout=8).items
        names = {item.metadata.name for item in deployments}
        return {item.id: instance_runtime(item, pods if item.deployment_name in names else []) for item in instances}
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
