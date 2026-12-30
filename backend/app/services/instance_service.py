from app.services.system_logs import observe as observe_event
import logging
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from kubernetes.utils.quantity import parse_quantity
from app.core.config import settings
from app.core.instance_options import CPU_OPTIONS_MILLICORES, MEMORY_OPTIONS_MIB, STORAGE_OPTIONS_GIB
from app.services.namespace_service import LIMITS_NAME, QUOTA_NAME, make_clients
from app.services.resource_quota_service import check_synced, QuotaError
from app.services.ssh_service import allowed_cidrs, create_ssh_resources

logger = logging.getLogger('uvicorn.error')


class CreationError(Exception):
    def __init__(self, code, status):
        self.code = code
        self.status = status
        super().__init__(code)


def make_instance_clients():
    core, _ = make_clients()
    return core, client.AppsV1Api()


def ensure_protection(core, namespace, user_quota):
    try:
        check_synced(user_quota)
    except QuotaError as error:
        raise CreationError(error.code, 409) from None
    try:
        quota = core.read_namespaced_resource_quota(QUOTA_NAME, namespace, _request_timeout=8)
        limit_range = core.read_namespaced_limit_range(LIMITS_NAME, namespace, _request_timeout=8)
    except ApiException as error:
        if error.status == 404:
            raise CreationError('namespace_protection_missing', 409) from None
        raise CreationError('kubernetes_unavailable', 503) from None
    # Existence alone is insufficient: an empty or weakened quota does not protect the namespace.
    expected = {'requests.cpu': f'{user_quota.cpu_quota_millicores}m', 'limits.cpu': f'{user_quota.cpu_quota_millicores}m',
        'requests.memory': f'{user_quota.memory_quota_mib}Mi', 'limits.memory': f'{user_quota.memory_quota_mib}Mi',
        'requests.storage': f'{user_quota.storage_quota_gib}Gi', 'pods': str(settings.user_namespace_quota_pods),
        'persistentvolumeclaims': str(settings.user_namespace_quota_pvcs)}
    try:
        hard = quota.spec.hard or {}
        if any(key not in hard or parse_quantity(hard[key]) != parse_quantity(value) for key, value in expected.items()):
            raise ValueError('quota mismatch')
        limits = {item.type: item for item in (limit_range.spec.limits or [])}
        bounds = [('Container', 'cpu', f'{min(CPU_OPTIONS_MILLICORES)}m', f'{settings.instance_max_cpu_millicores}m'),
                  ('Container', 'memory', f'{min(MEMORY_OPTIONS_MIB)}Mi', f'{settings.instance_max_memory_mib}Mi'),
                  ('PersistentVolumeClaim', 'storage', f'{min(STORAGE_OPTIONS_GIB)}Gi', f'{settings.instance_max_storage_gib}Gi')]
        for kind, resource, minimum, maximum in bounds:
            item = limits[kind]
            if parse_quantity(item.min[resource]) != parse_quantity(minimum) or parse_quantity(item.max[resource]) != parse_quantity(maximum):
                raise ValueError('limit range does not match configured protection')
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
        raise CreationError('resource_quota_mismatch', 409) from None


def _classify(error):
    if isinstance(error, ApiException) and error.status == 403 and 'exceeded quota' in (error.body or '').lower():
        return CreationError('quota_exceeded', 409)
    if isinstance(error, ApiException) and error.status == 409:
        return CreationError('resource_conflict', 409)
    return CreationError('kubernetes_unavailable', 503)


@observe_event('instance', 'kubernetes', success='submitted')
def create_resources(user, instance, image, core=None, apps=None):
    if core is None or apps is None:
        core, apps = make_instance_clients()
    namespace = user.namespace_name
    labels = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
              'mini-paas.io/user-id': str(user.id), 'mini-paas.io/instance-id': str(instance.id)}
    pvc = client.V1PersistentVolumeClaim(
        metadata=client.V1ObjectMeta(name=instance.pvc_name, namespace=namespace, labels=labels),
        spec=client.V1PersistentVolumeClaimSpec(access_modes=['ReadWriteOnce'], volume_mode='Filesystem',
            storage_class_name=settings.k8s_storage_class_name,
            resources=client.V1VolumeResourceRequirements(requests={'storage': f'{instance.storage_gib}Gi'})))
    amounts = {'cpu': f'{instance.cpu_millicores}m', 'memory': f'{instance.memory_mib}Mi'}
    container = client.V1Container(name='workload', image=instance.image_ref, image_pull_policy=image.image_pull_policy,
        command=image.startup_command, args=image.startup_args,
        resources=client.V1ResourceRequirements(requests=amounts, limits=amounts.copy()),
        volume_mounts=[client.V1VolumeMount(name='workspace', mount_path='/workspace')])
    volumes = [client.V1Volume(name='workspace', persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name=instance.pvc_name))]
    if getattr(instance, 'ssh_enabled', False):
        ssh_name = f'mp-{instance.id}-ssh'
        container.command = None
        container.args = None
        container.env = [client.V1EnvVar(name='MINI_PAAS_SSH_ENABLED', value='1'),
                         client.V1EnvVar(name='SSH_PASSWORD', value_from=client.V1EnvVarSource(secret_key_ref=client.V1SecretKeySelector(name=ssh_name, key='SSH_PASSWORD')))]
        container.ports = [client.V1ContainerPort(name='ssh', container_port=22, protocol='TCP')]
        container.readiness_probe = client.V1Probe(tcp_socket=client.V1TCPSocketAction(port=22), period_seconds=5)
        container.volume_mounts.append(client.V1VolumeMount(name='ssh-hostkeys', mount_path='/run/ssh-hostkeys', read_only=True))
        volumes.append(client.V1Volume(name='ssh-hostkeys', secret=client.V1SecretVolumeSource(secret_name=ssh_name,
            default_mode=0o400, items=[client.V1KeyToPath(key='ssh_host_ed25519_key', path='ssh_host_ed25519_key')])))
    template = client.V1PodTemplateSpec(metadata=client.V1ObjectMeta(labels=labels),
        spec=client.V1PodSpec(containers=[container], automount_service_account_token=False,
            volumes=volumes))
    deployment = client.V1Deployment(metadata=client.V1ObjectMeta(name=instance.deployment_name, namespace=namespace, labels=labels),
        spec=client.V1DeploymentSpec(replicas=1, selector=client.V1LabelSelector(match_labels=labels), template=template))
    if getattr(instance, 'ssh_enabled', False):
        deployment.spec.strategy = client.V1DeploymentStrategy(type='Recreate')
    try:
        from app.services.system_logs import emit_event
        created = core.create_namespaced_persistent_volume_claim(namespace, pvc, _request_timeout=8)
        emit_event('instance','pvc_create','submitted',namespace=namespace,resource_id=instance.pvc_name)
    except Exception as error:
        raise _classify(error) from None
    try:
        if getattr(instance, 'ssh_enabled', False):
            _, network = make_clients()
            create_ssh_resources(user, instance, core, network, allowed_cidrs(settings.ssh_allowed_cidrs))
        apps.create_namespaced_deployment(namespace, deployment, _request_timeout=8)
    except Exception as error:
        from app.services.system_logs import emit_event
        emit_event('instance','deployment_create','failed',error=error,dependency='kubernetes',namespace=namespace,resource_id=instance.id)
        # UID precondition prevents deletion of a replacement PVC with the same name.
        uid = getattr(created.metadata, 'uid', None)
        # A transport timeout or server error may have created the Deployment;
        # in that ambiguous case retain the PVC for manual reconciliation.
        definitive_failure = isinstance(error, ApiException) and error.status and 400 <= error.status < 500
        if uid and definitive_failure:
            try:
                core.delete_namespaced_persistent_volume_claim(instance.pvc_name, namespace,
                    body=client.V1DeleteOptions(preconditions=client.V1Preconditions(uid=uid)), _request_timeout=8)
                from app.services.system_logs import emit_event
                emit_event('instance','pvc_cleanup','submitted',resource_id=instance.pvc_name,namespace=namespace)
            except Exception as cleanup_error:
                from app.services.system_logs import emit_event
                emit_event('instance','pvc_cleanup','compensation_failed',error=cleanup_error,dependency='kubernetes',
                           resource_id=instance.pvc_name,namespace=namespace)
                logger.warning('PVC compensation failed: %s', type(cleanup_error).__name__)
        raise _classify(error) from None


def instance_runtime(instance, pods):
    matching = [p for p in pods if (p.metadata.labels or {}).get('mini-paas.io/instance-id') == str(instance.id)
                and (p.metadata.labels or {}).get('mini-paas.io/user-id') == str(instance.user_id)
                and (p.metadata.labels or {}).get('mini-paas.io/managed-by') == 'mini-paas']
    if not matching:
        return {'pod_name': None, 'pod_phase': 'Unknown', 'pod_ready': False, 'pod_created_at': None, 'node_name': None,
                'restart_count': 0, 'container_waiting_reason': None, 'container_terminated_reason': None}
    pod = sorted(matching, key=lambda p: str(getattr(p.metadata, 'creation_timestamp', None) or ''), reverse=True)[0]
    statuses = pod.status.container_statuses or []
    waiting = next((s.state.waiting.reason for s in statuses if s.state and s.state.waiting), None)
    terminated = next((s.state.terminated.reason for s in statuses if s.state and s.state.terminated), None)
    return {'pod_name': pod.metadata.name, 'pod_phase': pod.status.phase or 'Unknown',
            'pod_created_at': getattr(pod.metadata, 'creation_timestamp', None),
            'pod_ready': any(c.type == 'Ready' and c.status == 'True' for c in (getattr(pod.status, 'conditions', None) or [])), 'node_name': pod.spec.node_name,
            'restart_count': sum(s.restart_count or 0 for s in statuses),
            'container_waiting_reason': waiting, 'container_terminated_reason': terminated}
