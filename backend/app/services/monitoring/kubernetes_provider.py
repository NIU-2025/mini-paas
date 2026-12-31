"""Kubernetes reads for the monitoring service. Never mutate cluster resources."""
from app.services.system_logs import observe as observe_event
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from app.services.namespace_service import make_clients
from app.services.instance_lifecycle import instance_pods, verify_ownership, OwnershipError
from .log_sanitizer import redact

TIMEOUT = 8
COMPONENTS = {
    'CoreDNS': ('coredns', 'kube-dns'),
    'kube-proxy': ('kube-proxy',),
    'Calico': ('calico-node', 'calico-kube-controllers', 'calico-typha', 'calico'),
    'kube-apiserver': ('kube-apiserver',),
    'kube-controller-manager': ('kube-controller-manager',),
    'kube-scheduler': ('kube-scheduler',),
    'etcd': ('etcd',),
}


def clients():
    core, _ = make_clients()
    return core, client.CustomObjectsApi()


def namespace_exists(core, name):
    try:
        core.read_namespace(name, _request_timeout=TIMEOUT)
        return True
    except ApiException as error:
        if error.status == 404:
            return False
        raise


@observe_event('monitoring', 'kubernetes', failures_only=True)
def cluster_snapshot(core):
    nodes = core.list_node(_request_timeout=TIMEOUT).items
    pods = core.list_pod_for_all_namespaces(_request_timeout=TIMEOUT).items
    existing = {item.metadata.name for item in core.list_namespace(_request_timeout=TIMEOUT).items}
    return nodes, pods, existing


def namespace_pods(core, namespace):
    return core.list_namespaced_pod(namespace, _request_timeout=TIMEOUT).items


@observe_event('monitoring', 'kubernetes', failures_only=True)
def node_snapshot(core, name):
    node = core.read_node(name, _request_timeout=TIMEOUT)
    pods = core.list_pod_for_all_namespaces(field_selector=f'spec.nodeName={name}', _request_timeout=TIMEOUT).items
    return node, pods


def pending_claims(core):
    return [{'namespace': p.metadata.namespace, 'name': p.metadata.name}
            for p in core.list_persistent_volume_claim_for_all_namespaces(_request_timeout=TIMEOUT).items
            if p.status.phase == 'Pending']


def list_pods(core, limit):
    result = core.list_pod_for_all_namespaces(limit=limit, _request_timeout=TIMEOUT)
    return result.items, bool(result.metadata and result.metadata._continue)


def check_owner(pod, owner, instance):
    if not instance or not owner.namespace_name or pod.metadata.namespace != owner.namespace_name:
        raise PermissionError()
    try:
        verify_ownership(pod, owner, instance)
    except OwnershipError:
        raise PermissionError() from None


def owned_pods(core, owner, instance):
    if instance.user_id != owner.id or not owner.namespace_name:
        raise PermissionError()
    pods = instance_pods(core, owner, instance)
    for pod in pods:
        check_owner(pod, owner, instance)
    return sorted(pods, key=lambda p: str(p.metadata.creation_timestamp or ''), reverse=True)


@observe_event('monitoring', 'kubernetes', failures_only=True)
def read_pod(core, namespace, name):
    return core.read_namespaced_pod(name, namespace, _request_timeout=TIMEOUT)


def container_states(pod):
    result = []
    statuses = {s.name: s for s in (pod.status.container_statuses or [])}
    for spec in pod.spec.containers or []:
        name = getattr(spec, 'name', None)
        status = statuses.get(name)
        state = status.state if status else None
        previous = status.last_state if status else None
        result.append({
            'name': name, 'ready': bool(status and status.ready),
            'state': 'Waiting' if state and state.waiting else 'Terminated' if state and state.terminated
                     else 'Running' if state and state.running else 'Unknown',
            'reason': (state.waiting or state.terminated).reason if state and (state.waiting or state.terminated) else None,
            'last_reason': previous.terminated.reason if previous and previous.terminated else None,
            'restarts': status.restart_count if status else None,
        })
    return result


def conditions(node):
    return [{'type': c.type, 'status': c.status, 'reason': getattr(c, 'reason', None),
             'message': redact(getattr(c, 'message', None), 400),
             'last_transition': getattr(c, 'last_transition_time', None)} for c in node.status.conditions or []]


@observe_event('monitoring', 'kubernetes', failures_only=True)
def logs(core, pod, container, tail_lines):
    if not 1 <= tail_lines <= 500:
        raise ValueError('invalid line count')
    containers = [c.name for c in (pod.spec.containers or []) + (getattr(pod.spec, 'init_containers', None) or [])]
    if container is None and len(containers) == 1:
        container = containers[0]
    if not container or container not in containers:
        raise ValueError('invalid container')
    text = core.read_namespaced_pod_log(pod.metadata.name, pod.metadata.namespace, container=container,
                                       tail_lines=tail_lines, limit_bytes=65536, timestamps=True,
                                       _request_timeout=TIMEOUT)
    clean = redact(text, 65536)
    return {'container': container, 'logs': clean[-12000:], 'truncated': len(clean) > 12000 or len(text.encode()) >= 65536}


def event_row(event):
    return {'object': event.involved_object.name, 'reason': event.reason, 'type': event.type,
            'message': redact(event.message, 600), 'count': event.count,
            'time': event.last_timestamp or event.event_time or event.metadata.creation_timestamp}


@observe_event('monitoring', 'kubernetes', failures_only=True)
def events(core, obj, is_node=False):
    uid = obj.metadata.uid
    if not uid:
        raise ValueError('missing uid')
    if is_node:
        # Some kubelet events identify a Node by its name rather than its UID.
        result = core.list_event_for_all_namespaces(
            field_selector=f'involvedObject.kind=Node,involvedObject.name={obj.metadata.name}',
            _request_timeout=TIMEOUT)
    else:
        result = core.list_namespaced_event(obj.metadata.namespace, field_selector=f'involvedObject.uid={uid}',
                                            _request_timeout=TIMEOUT)
    rows = [event_row(e) for e in result.items
            if not is_node or e.involved_object.uid in (None, '', uid, obj.metadata.name)]
    return sorted(rows, key=lambda r: str(r['time'] or ''), reverse=True)[:50]


def node_events(core, name):
    return events(core, core.read_node(name, _request_timeout=TIMEOUT), is_node=True)


def component_name(obj):
    meta = obj.metadata
    if meta.namespace not in ('kube-system', 'calico-system'):
        return None
    labels = meta.labels or {}
    names = [meta.name, *(r.name for r in meta.owner_references or [])]
    for component, aliases in COMPONENTS.items():
        if meta.namespace == 'calico-system' and component != 'Calico':
            continue
        if (any(labels.get(k) in aliases for k in ('k8s-app', 'component', 'app.kubernetes.io/name', 'app'))
                or any(n == a or n.startswith(a + '-') for a in aliases for n in names)):
            return component
    return None


@observe_event('monitoring', 'kubernetes', failures_only=True)
def components(core):
    apps = client.AppsV1Api()
    rows = {name: {'name': name, 'pods': [], 'controllers': [], 'events': []} for name in COMPONENTS}
    warnings = []
    for ns in ('kube-system', 'calico-system'):
        by_uid = {}
        try:
            pods = namespace_pods(core, ns)
        except ApiException as exc:
            if exc.status == 404 and ns == 'calico-system':
                continue
            warnings.append(f'{ns} Pod 状态不可用')
            continue
        except Exception:
            warnings.append(f'{ns} Pod 状态不可用')
            continue
        for pod in pods:
            name = component_name(pod)
            if not name:
                continue
            by_uid[pod.metadata.uid] = rows[name]
            containers = container_states(pod)
            rows[name]['pods'].append({
                'name': pod.metadata.name, 'namespace': ns, 'node': pod.spec.node_name,
                'phase': pod.status.phase, 'containers': containers,
                'ready': pod.status.phase == 'Running' and bool(containers) and all(c['ready'] for c in containers),
                'restarts': sum(c['restarts'] or 0 for c in containers),
            })
        for kind, fetch in [('Deployment', apps.list_namespaced_deployment), ('DaemonSet', apps.list_namespaced_daemon_set)]:
            try:
                for item in fetch(ns, _request_timeout=TIMEOUT).items:
                    name = component_name(item)
                    if not name:
                        continue
                    by_uid[item.metadata.uid] = rows[name]
                    ready, desired = ((item.status.number_ready, item.status.desired_number_scheduled)
                                      if kind == 'DaemonSet' else (item.status.ready_replicas, item.spec.replicas))
                    rows[name]['controllers'].append({'name': item.metadata.name, 'namespace': ns, 'kind': kind,
                                                      'ready': ready, 'desired': desired})
            except Exception:
                warnings.append(f'{ns} {kind} 副本状态不可用')
        try:
            for event in core.list_namespaced_event(ns, _request_timeout=TIMEOUT).items:
                row = by_uid.get(event.involved_object.uid)
                if row:
                    row['events'].append(event_row(event))
        except Exception:
            warnings.append(f'{ns} 事件不可用')
    for row in rows.values():
        row['events'] = sorted(row['events'], key=lambda r: str(r['time'] or ''), reverse=True)[:8]
        row['healthy'] = (all(p['ready'] for p in row['pods']) and
                          all(c['ready'] == c['desired'] and c['desired'] for c in row['controllers'])) if row['pods'] else None
    return list(rows.values()), warnings
