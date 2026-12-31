import logging
from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.instance_options import CPU_OPTIONS_MILLICORES, MEMORY_OPTIONS_MIB, STORAGE_OPTIONS_GIB
from app.models import UserResourceQuota
from app.services.resource_quota_service import build_namespace_resource_quota, quota_snapshot, quota_sync_guard

logger = logging.getLogger('uvicorn.error') # 用于记录命名空间服务相关的日志信息
QUOTA_NAME = 'mini-paas-quota' # 命名空间资源配额的名称
LIMITS_NAME = 'mini-paas-limits' # 命名空间资源限制的名称
EXEC_BINDING_NAME = 'mini-paas-backend-pod-exec' # 执行角色绑定的名称


def provision_exec_rolebinding(namespace):
    rbac = client.RbacAuthorizationV1Api()
    body = client.V1RoleBinding(
        metadata=client.V1ObjectMeta(name=EXEC_BINDING_NAME, namespace=namespace),
        role_ref=client.V1RoleRef(api_group='rbac.authorization.k8s.io', kind='ClusterRole', name='mini-paas-user-pod-exec'),
        subjects=[client.RbacV1Subject(kind='ServiceAccount', name='mini-paas-backend', namespace='niu-service')])
    try:
        existing = rbac.read_namespaced_role_binding(EXEC_BINDING_NAME, namespace, _request_timeout=8)
    except ApiException as error:
        if error.status != 404:
            raise
        try:
            rbac.create_namespaced_role_binding(namespace, body, _request_timeout=8)
            return
        except ApiException as creation_error:
            if creation_error.status != 409:
                raise
        existing = rbac.read_namespaced_role_binding(EXEC_BINDING_NAME, namespace, _request_timeout=8)
    ref, subjects = existing.role_ref, existing.subjects or []
    if ((ref.api_group, ref.kind, ref.name) != ('rbac.authorization.k8s.io', 'ClusterRole', 'mini-paas-user-pod-exec')
            or len(subjects) != 1 or (subjects[0].kind, subjects[0].name, subjects[0].namespace)
            != ('ServiceAccount', 'mini-paas-backend', 'niu-service')):
        raise ValueError('exec role binding conflict')


def provision_ssh_rolebinding(namespace):
    rbac = client.RbacAuthorizationV1Api()
    name = 'mini-paas-backend-ssh'
    role = 'mini-paas-user-ssh-resources'
    body = client.V1RoleBinding(metadata=client.V1ObjectMeta(name=name, namespace=namespace),
        role_ref=client.V1RoleRef(api_group='rbac.authorization.k8s.io', kind='ClusterRole', name=role),
        subjects=[client.RbacV1Subject(kind='ServiceAccount', name='mini-paas-backend', namespace='niu-service')])
    try:
        existing = rbac.read_namespaced_role_binding(name, namespace, _request_timeout=8)
    except ApiException as error:
        if error.status != 404:
            raise
        try:
            rbac.create_namespaced_role_binding(namespace, body, _request_timeout=8)
            return
        except ApiException as error:
            if error.status != 409:
                raise
        existing = rbac.read_namespaced_role_binding(name, namespace, _request_timeout=8)
    ref, subjects = existing.role_ref, existing.subjects or []
    if ((ref.api_group, ref.kind, ref.name) != ('rbac.authorization.k8s.io', 'ClusterRole', role)
            or len(subjects) != 1 or (subjects[0].kind, subjects[0].name, subjects[0].namespace)
            != ('ServiceAccount', 'mini-paas-backend', 'niu-service')):
        raise ValueError('SSH role binding conflict')


def make_clients():
    # Production must never fall back to a local administrator kubeconfig.
    if settings.app_env.lower() == 'production':
        config.load_incluster_config()
    else:
        config.load_kube_config()
    return client.CoreV1Api(), client.NetworkingV1Api()


def provision_resource_limits(core, namespace, user_quota):
    quota = build_namespace_resource_quota(user_quota)
    limits = {'metadata': {'name': LIMITS_NAME}, 'spec': {'limits': [
        {'type': 'Container', 'min': {'cpu': f'{min(CPU_OPTIONS_MILLICORES)}m', 'memory': f'{min(MEMORY_OPTIONS_MIB)}Mi'},
         'max': {'cpu': f'{settings.instance_max_cpu_millicores}m', 'memory': f'{settings.instance_max_memory_mib}Mi'}},
        {'type': 'PersistentVolumeClaim', 'min': {'storage': f'{min(STORAGE_OPTIONS_GIB)}Gi'},
         'max': {'storage': f'{settings.instance_max_storage_gib}Gi'}}]}}
    for name, body, read, create, patch in [
        (QUOTA_NAME, quota, core.read_namespaced_resource_quota, core.create_namespaced_resource_quota, core.patch_namespaced_resource_quota),
        (LIMITS_NAME, limits, core.read_namespaced_limit_range, core.create_namespaced_limit_range, core.patch_namespaced_limit_range),
    ]:
        try:
            read(name, namespace, _request_timeout=8)
        except ApiException as error:
            if error.status != 404:
                raise
            try:
                create(namespace, body, _request_timeout=8)
            except ApiException as creation_error:
                if creation_error.status != 409:
                    raise
        patch(name, namespace, body, _request_timeout=8)

# 
from app.services.system_logs import observe as observe_event, emit_event


@observe_event('namespace','kubernetes',success='completed')
def provision_user_namespace(db, user) -> bool:
    user_id, username, namespace = user.id, user.username, user.namespace_name
    snapshot = None
    # Callers commit user changes first; end the read transaction before network work.
    db.rollback()
    try:
        if namespace != username:
            raise ValueError('namespace mismatch')
        with quota_sync_guard(db.get_bind(), user_id) as connection:
            with Session(bind=connection) as work:
                quota = work.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)).first()
                if quota is None:
                    raise ValueError('quota missing')
                snapshot = quota_snapshot(quota)
                work.commit()
                connection.commit()
                if (snapshot.cpu_allocated_millicores > snapshot.cpu_quota_millicores or
                    snapshot.memory_allocated_mib > snapshot.memory_quota_mib or
                    snapshot.storage_allocated_gib > snapshot.storage_quota_gib):
                    locked = work.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id).with_for_update()).first()
                    if locked.quota_version == snapshot.quota_version:
                        locked.k8s_sync_status = 'error'
                        locked.k8s_sync_error_code = 'existing_allocations_exceed_default'
                    work.commit()
                    connection.commit()
                    raise ValueError('allocated exceeds quota')
                core, network = make_clients()
                labels = {'app.kubernetes.io/managed-by': 'mini-paas',
                  'mini-paas.io/managed-by': 'mini-paas',
                  'mini-paas.io/user-id': str(user_id),
                  'pod-security.kubernetes.io/enforce': 'baseline'}
                try:
                    existing = core.read_namespace(namespace)
                except ApiException as error:
                    if error.status != 404:
                        raise
                    try:
                        core.create_namespace(client.V1Namespace(metadata=client.V1ObjectMeta(name=namespace, labels=labels)))
                    except ApiException as creation_error:
                        if creation_error.status != 409:
                            raise
                    existing = core.read_namespace(namespace)
                if (existing.metadata.labels or {}).get('mini-paas.io/user-id') != str(user_id):
                    raise ValueError('namespace ownership conflict')
                core.patch_namespace(namespace, {'metadata': {'labels': labels}})
                provision_exec_rolebinding(namespace)
                provision_ssh_rolebinding(namespace)
                policy = {'apiVersion': 'networking.k8s.io/v1', 'kind': 'NetworkPolicy',
                          'metadata': {'name': 'default-deny-ingress', 'namespace': namespace},
                          'spec': {'podSelector': {}, 'policyTypes': ['Ingress'], 'ingress': [{'from': [{'podSelector': {}}]}]}}
                try:
                    network.read_namespaced_network_policy('default-deny-ingress', namespace)
                except ApiException as error:
                    if error.status != 404:
                        raise
                    try:
                        network.create_namespaced_network_policy(namespace, policy)
                    except ApiException as creation_error:
                        if creation_error.status != 409:
                            raise
                network.patch_namespaced_network_policy('default-deny-ingress', namespace, policy)
                provision_resource_limits(core, namespace, snapshot)
                locked = work.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id).with_for_update()).first()
                if locked is None:
                    raise ValueError('quota missing')
                if locked.quota_version == snapshot.quota_version:
                    locked.k8s_synced_version = snapshot.quota_version
                    locked.k8s_sync_status = 'synced'
                    locked.k8s_sync_error_code = None
                else:
                    locked.k8s_sync_status = 'pending'
                work.commit()
                connection.commit()
        user.namespace_status = 'ready'
        db.commit()
        return True
    except Exception as error:
        # API exceptions can contain response bodies; never log them.
        emit_event('namespace','provision','failed',dependency='kubernetes',error=error,namespace=namespace,target_user_id=user_id)
        logger.warning('Namespace provisioning failed: %s', type(error).__name__)
        db.rollback()
        if snapshot is not None:
            quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id).with_for_update()).first()
            if quota is not None and quota.quota_version == snapshot.quota_version:
                quota.k8s_sync_status = 'error'
                if quota.k8s_sync_error_code != 'existing_allocations_exceed_default':
                    quota.k8s_sync_error_code = 'namespace_sync_failed'
        user.namespace_status = 'failed'
        db.commit()
        return False
