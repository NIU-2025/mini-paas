"""Per-instance SSH objects. Kubernetes Secret is the credential authority."""
from app.services.system_logs import observe as observe_event
import ipaddress
import secrets
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from app.services.instance_lifecycle import read_optional, verify_ownership


def allowed_cidrs(value):
    entries = [x.strip() for x in value.split(',') if x.strip()]
    if not entries:
        raise ValueError('SSH client CIDRs are required')
    result = []
    for entry in entries:
        network = ipaddress.ip_network(entry, strict=True)
        if network.prefixlen == 0:
            raise ValueError('unrestricted SSH CIDR')
        result.append(str(network))
    return result


def make_ssh_resources(user, instance, cidrs):
    name = f'mp-{instance.id}-ssh'
    labels = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
              'mini-paas.io/user-id': str(user.id), 'mini-paas.io/instance-id': str(instance.id)}
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()).decode()
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    secret = client.V1Secret(metadata=client.V1ObjectMeta(name=name, namespace=user.namespace_name, labels=labels),
        string_data={'SSH_PASSWORD': secrets.token_urlsafe(32), 'ssh_host_ed25519_key': private, 'ssh_host_ed25519_key.pub': public})
    policy = client.V1NetworkPolicy(metadata=client.V1ObjectMeta(name=name + '-ingress', namespace=user.namespace_name, labels=labels),
        spec=client.V1NetworkPolicySpec(pod_selector=client.V1LabelSelector(match_labels=labels), policy_types=['Ingress'],
            ingress=[client.V1NetworkPolicyIngressRule(_from=[client.V1NetworkPolicyPeer(ip_block=client.V1IPBlock(cidr=x)) for x in cidrs],
                ports=[client.V1NetworkPolicyPort(protocol='TCP', port=22)])]))
    service = client.V1Service(metadata=client.V1ObjectMeta(name=name, namespace=user.namespace_name, labels=labels),
        spec=client.V1ServiceSpec(type='NodePort', external_traffic_policy='Local', selector=labels,
            ports=[client.V1ServicePort(name='ssh', protocol='TCP', port=22, target_port=22)]))
    return secret, policy, service


@observe_event('ssh', 'kubernetes', success='submitted')
def create_ssh_resources(user, instance, core, network, cidrs):
    secret, policy, service = make_ssh_resources(user, instance, cidrs)
    ns = user.namespace_name
    for body, read, create in ((policy, network.read_namespaced_network_policy, network.create_namespaced_network_policy),
                               (secret, core.read_namespaced_secret, core.create_namespaced_secret),
                               (service, core.read_namespaced_service, core.create_namespaced_service)):
        existing = read_optional(read, body.metadata.name, ns)
        if existing is None:
            try:
                create(ns, body, _request_timeout=8)
                continue
            except ApiException as error:
                if error.status != 409:
                    raise
                existing = read_optional(read, body.metadata.name, ns)
        if existing is None:
            raise ValueError('resource conflict')
        verify_ownership(existing, user, instance)
        if body is secret:
            if not existing.data or not all(existing.data.get(key) for key in ('SSH_PASSWORD', 'ssh_host_ed25519_key', 'ssh_host_ed25519_key.pub')):
                raise ValueError('incomplete SSH secret')
        elif body is service:
            ports = existing.spec.ports or []
            if (existing.spec.type != 'NodePort' or existing.spec.external_traffic_policy != 'Local'
                    or existing.spec.selector != service.spec.selector or len(ports) != 1
                    or ports[0].port != 22 or ports[0].target_port != 22 or not ports[0].node_port):
                raise ValueError('SSH service conflict')
        else:
            api = client.ApiClient()
            if api.sanitize_for_serialization(existing.spec) != api.sanitize_for_serialization(policy.spec):
                raise ValueError('SSH network policy conflict')
