"""Ownership-checked Kubernetes operations for instance lifecycle."""
from kubernetes import client
from kubernetes.client.exceptions import ApiException


class OwnershipError(Exception):
    pass


class WorkloadNotFound(Exception):
    pass


def verify_ownership(resource, user, instance):
    if instance.user_id != user.id:
        raise OwnershipError('user ownership conflict')
    labels = resource.metadata.labels or {}
    expected = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
                'mini-paas.io/user-id': str(user.id), 'mini-paas.io/instance-id': str(instance.id)}
    if any(labels.get(key) != value for key, value in expected.items()) or not resource.metadata.uid:
        raise OwnershipError('resource ownership conflict')


def read_optional(read, name, namespace):
    try:
        return read(name, namespace, _request_timeout=8)
    except ApiException as error:
        if error.status == 404:
            return None
        raise


def instance_pods(core, user, instance):
    selector = f'mini-paas.io/managed-by=mini-paas,mini-paas.io/user-id={user.id},mini-paas.io/instance-id={instance.id}'
    return core.list_namespaced_pod(user.namespace_name, label_selector=selector, _request_timeout=8).items


def _deployment(user, instance, apps):
    deployment = read_optional(apps.read_namespaced_deployment, instance.deployment_name, user.namespace_name)
    if deployment is None:
        raise WorkloadNotFound()
    verify_ownership(deployment, user, instance)
    return deployment


def scale_instance(user, instance, apps, replicas):
    deployment = _deployment(user, instance, apps)
    apps.patch_namespaced_deployment(instance.deployment_name, user.namespace_name,
        {'metadata': {'resourceVersion': deployment.metadata.resource_version}, 'spec': {'replicas': replicas}}, _request_timeout=8)


def restart_instance(user, instance, apps, timestamp):
    deployment = _deployment(user, instance, apps)
    apps.patch_namespaced_deployment(instance.deployment_name, user.namespace_name,
        {'metadata': {'resourceVersion': deployment.metadata.resource_version},
         'spec': {'template': {'metadata': {'annotations': {'mini-paas.io/restarted-at': timestamp}}}}}, _request_timeout=8)


def cleanup_instance(user, instance, core, apps):
    """One non-blocking cleanup step; True only after all owned objects disappear."""
    namespace = user.namespace_name
    deployment = read_optional(apps.read_namespaced_deployment, instance.deployment_name, namespace)
    if deployment is not None:
        verify_ownership(deployment, user, instance)
        if not deployment.metadata.deletion_timestamp:
            try:
                apps.delete_namespaced_deployment(instance.deployment_name, namespace,
                    body=client.V1DeleteOptions(propagation_policy='Foreground',
                        preconditions=client.V1Preconditions(uid=deployment.metadata.uid)), _request_timeout=8)
            except ApiException as error:
                if error.status != 404:
                    raise
        return False
    if instance_pods(core, user, instance):
        return False
    if getattr(instance, 'ssh_enabled', False):
        network = client.NetworkingV1Api()
        name = f'mp-{instance.id}-ssh'
        for resource_name, read, delete in (
            (name, core.read_namespaced_service, core.delete_namespaced_service),
            (name + '-ingress', network.read_namespaced_network_policy, network.delete_namespaced_network_policy),
            (name, core.read_namespaced_secret, core.delete_namespaced_secret),
        ):
            resource = read_optional(read, resource_name, namespace)
            if resource is not None:
                verify_ownership(resource, user, instance)
                if not resource.metadata.deletion_timestamp:
                    try:
                        delete(resource_name, namespace, body=client.V1DeleteOptions(
                            preconditions=client.V1Preconditions(uid=resource.metadata.uid)), _request_timeout=8)
                    except ApiException as error:
                        if error.status != 404:
                            raise
                return False
    pvc = read_optional(core.read_namespaced_persistent_volume_claim, instance.pvc_name, namespace)
    if pvc is not None:
        verify_ownership(pvc, user, instance)
        if not pvc.metadata.deletion_timestamp:
            try:
                core.delete_namespaced_persistent_volume_claim(instance.pvc_name, namespace,
                    body=client.V1DeleteOptions(preconditions=client.V1Preconditions(uid=pvc.metadata.uid)), _request_timeout=8)
            except ApiException as error:
                if error.status != 404:
                    raise
        return False
    return True
