import logging
from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from app.core.config import settings
from app.core.instance_options import CPU_OPTIONS_MILLICORES, MEMORY_OPTIONS_MIB, STORAGE_OPTIONS_GIB

logger = logging.getLogger('uvicorn.error')
QUOTA_NAME = 'mini-paas-quota'
LIMITS_NAME = 'mini-paas-limits'


def make_clients():
    # Production must never fall back to a local administrator kubeconfig.
    if settings.app_env.lower() == 'production':
        config.load_incluster_config()
    else:
        config.load_kube_config()
    return client.CoreV1Api(), client.NetworkingV1Api()


def provision_resource_limits(core, namespace):
    quota = {'metadata': {'name': QUOTA_NAME}, 'spec': {'hard': {
        'requests.cpu': settings.user_namespace_quota_cpu, 'limits.cpu': settings.user_namespace_quota_cpu,
        'requests.memory': settings.user_namespace_quota_memory, 'limits.memory': settings.user_namespace_quota_memory,
        'requests.storage': settings.user_namespace_quota_storage, 'pods': str(settings.user_namespace_quota_pods),
        'persistentvolumeclaims': str(settings.user_namespace_quota_pvcs)}}}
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
            read(name, namespace)
        except ApiException as error:
            if error.status != 404:
                raise
            try:
                create(namespace, body)
            except ApiException as creation_error:
                if creation_error.status != 409:
                    raise
        patch(name, namespace, body)


def provision_user_namespace(db, user) -> bool:
    try:
        if user.namespace_name != user.username:
            raise ValueError('namespace mismatch')
        core, network = make_clients()
        labels = {'app.kubernetes.io/managed-by': 'mini-paas',
                  'mini-paas.io/managed-by': 'mini-paas',
                  'mini-paas.io/user-id': str(user.id),
                  'pod-security.kubernetes.io/enforce': 'baseline'}
        try:
            existing = core.read_namespace(user.namespace_name)
        except ApiException as error:
            if error.status != 404:
                raise
            try:
                core.create_namespace(client.V1Namespace(metadata=client.V1ObjectMeta(name=user.namespace_name, labels=labels)))
            except ApiException as creation_error:
                if creation_error.status != 409:
                    raise
            existing = core.read_namespace(user.namespace_name)
        if (existing.metadata.labels or {}).get('mini-paas.io/user-id') != str(user.id):
            raise ValueError('namespace ownership conflict')
        core.patch_namespace(user.namespace_name, {'metadata': {'labels': labels}})
        policy = {'apiVersion': 'networking.k8s.io/v1', 'kind': 'NetworkPolicy',
                  'metadata': {'name': 'default-deny-ingress', 'namespace': user.namespace_name},
                  'spec': {'podSelector': {}, 'policyTypes': ['Ingress'], 'ingress': [{'from': [{'podSelector': {}}]}]}}
        try:
            network.read_namespaced_network_policy('default-deny-ingress', user.namespace_name)
        except ApiException as error:
            if error.status != 404:
                raise
            try:
                network.create_namespaced_network_policy(user.namespace_name, policy)
            except ApiException as creation_error:
                if creation_error.status != 409:
                    raise
        network.patch_namespaced_network_policy('default-deny-ingress', user.namespace_name, policy)
        provision_resource_limits(core, user.namespace_name)
        user.namespace_status = 'ready'
        db.commit()
        return True
    except Exception as error:
        # API exceptions can contain response bodies; never log them.
        logger.warning('Namespace provisioning failed: %s', type(error).__name__)
        db.rollback()
        user.namespace_status = 'failed'
        db.commit()
        return False
