from collections import Counter
from datetime import datetime, timezone
from decimal import ROUND_CEILING
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from kubernetes.utils.quantity import parse_quantity
from app.services.namespace_service import make_clients


def cpu_millicores(value):
    return None if value is None else int((parse_quantity(str(value)) * 1000).to_integral_value(rounding=ROUND_CEILING))


def memory_bytes(value):
    return None if value is None else int(parse_quantity(str(value)).to_integral_value(rounding=ROUND_CEILING))


def _resources(container, kind, resource, convert):
    resources = getattr(container, 'resources', None)
    values = getattr(resources, kind, None) or {}
    return convert(values.get(resource))


def pod_resources(pod):
    containers = pod.spec.containers or []
    init = pod.spec.init_containers or []
    overhead = pod.spec.overhead or {}
    result = {}
    for resource, convert, unit in [('cpu', cpu_millicores, 'millicores'), ('memory', memory_bytes, 'bytes')]:
        for kind in ('requests', 'limits'):
            regular = [_resources(c, kind, resource, convert) for c in containers]
            initial = [_resources(c, kind, resource, convert) for c in init]
            # An unspecified limit is unlimited, not zero.
            value = None if kind == 'limits' and (any(v is None for v in regular + initial) or not regular) else max(sum(v or 0 for v in regular), max((v or 0 for v in initial), default=0)) + (convert(overhead.get(resource)) or 0)
            result[f'{resource}_{kind}_{unit}'] = value
    result['requests_estimated'] = bool(getattr(pod.spec, 'resources', None) or any(getattr(c, 'restart_policy', None) == 'Always' for c in init))
    return result


def _pod_metric(metric):
    if metric is None or not metric.get('containers'):
        return None, None
    try:
        usage = [c['usage'] for c in metric['containers']]
        if any('cpu' not in item or 'memory' not in item for item in usage):
            return None, None
        return sum(cpu_millicores(item['cpu']) for item in usage), sum(memory_bytes(item['memory']) for item in usage)
    except (KeyError, ValueError, TypeError, ArithmeticError):
        return None, None


def pod_info(pod, metrics):
    metric = metrics.get((pod.metadata.namespace, pod.metadata.name))
    cpu, memory = _pod_metric(metric)
    expected = {getattr(container, 'name', None) for container in pod.spec.containers or []} - {None}
    received = {item.get('name') for item in metric.get('containers', [])} if metric else set()
    if expected and not expected.issubset(received):
        cpu, memory = None, None
    statuses = pod.status.container_statuses or []
    return {'name': pod.metadata.name, 'namespace': pod.metadata.namespace,
            'phase': pod.status.phase or 'Unknown', 'ready': bool(statuses) and all(s.ready for s in statuses),
            'node_name': pod.spec.node_name, 'restart_count': sum(s.restart_count or 0 for s in statuses),
            'created_at': pod.metadata.creation_timestamp, **pod_resources(pod),
            'cpu_usage_millicores': cpu, 'memory_usage_bytes': memory}


def aggregate_namespace(namespace, pods, metrics, metrics_available):
    selected = [p for p in pods if p.metadata.namespace == namespace]
    rows = [pod_info(p, metrics) for p in selected]
    active = [p for p in rows if p['phase'] not in ('Succeeded', 'Failed')]
    running = [p for p in rows if p['phase'] == 'Running']
    complete = metrics_available and all(p['cpu_usage_millicores'] is not None and p['memory_usage_bytes'] is not None for p in running)
    counts = Counter(p['phase'] for p in rows)
    return {'pod_count': len(rows), 'running_pod_count': counts['Running'], 'pending_pod_count': counts['Pending'],
            'failed_pod_count': counts['Failed'], 'pod_phase_counts': dict(counts),
            'cpu_requests_millicores': sum(p['cpu_requests_millicores'] for p in active),
            'memory_requests_bytes': sum(p['memory_requests_bytes'] for p in active),
            'requests_estimated': any(p['requests_estimated'] for p in active),
            'cpu_usage_millicores': sum(p['cpu_usage_millicores'] for p in running) if complete else None,
            'memory_usage_bytes': sum(p['memory_usage_bytes'] for p in running) if complete else None,
            'metrics_complete': complete, 'pods': rows}


def _percent(value, base):
    return round(value * 100 / base, 1) if value is not None and base else None


def _metric_value(convert, value):
    try:
        return convert(value)
    except (ValueError, TypeError, ArithmeticError):
        return None


def node_info(node, pods, metrics, node_metrics):
    name = node.metadata.name
    active = [p for p in pods if p.spec.node_name == name and p.status.phase not in ('Succeeded', 'Failed')]
    rows = [pod_info(p, metrics) for p in active]
    capacity = node.status.capacity or {}
    allocatable = node.status.allocatable or {}
    metric = node_metrics.get(name)
    usage = metric.get('usage', {}) if metric else {}
    result = {'name': name, 'internal_ip': next((a.address for a in node.status.addresses or [] if a.type == 'InternalIP'), None),
              'ready': any(c.type == 'Ready' and c.status == 'True' for c in node.status.conditions or []),
              'unschedulable': bool(node.spec.unschedulable), 'pod_count': len(rows),
              'requests_estimated': any(p['requests_estimated'] for p in rows),
              'metrics_timestamp': metric.get('timestamp') if metric else None,
              'metrics_window': metric.get('window') if metric else None}
    for resource, convert, unit in [('cpu', cpu_millicores, 'millicores'), ('memory', memory_bytes, 'bytes')]:
        cap = convert(capacity.get(resource)); alloc = convert(allocatable.get(resource)); use = _metric_value(convert, usage.get(resource))
        req = sum(row[f'{resource}_requests_{unit}'] for row in rows)
        result.update({f'{resource}_capacity_{unit}': cap, f'{resource}_allocatable_{unit}': alloc,
                       f'{resource}_requests_{unit}': req, f'{resource}_usage_{unit}': use,
                       f'{resource}_remaining_{unit}': max(alloc - req, 0) if alloc is not None else None,
                       f'{resource}_usage_percent': _percent(use, cap), f'{resource}_requests_percent': _percent(req, alloc)})
    return result


def clients():
    core, _ = make_clients()
    return core, client.CustomObjectsApi()


def get_metrics(custom, plural, namespace=None):
    try:
        params = {'group': 'metrics.k8s.io', 'version': 'v1beta1', 'plural': plural, '_request_timeout': 8}
        data = custom.list_namespaced_custom_object(namespace=namespace, **params) if namespace else custom.list_cluster_custom_object(**params)
        return data.get('items', []), True
    except Exception:
        return [], False


def metric_maps(items, is_node=False):
    return {(m['metadata']['name'] if is_node else (m['metadata']['namespace'], m['metadata']['name'])): m for m in items}


def namespace_exists(core, name):
    try:
        core.read_namespace(name, _request_timeout=8)
        return True
    except ApiException as error:
        if error.status == 404:
            return False
        raise


def overview(users):
    core, custom = clients()
    nodes = core.list_node(_request_timeout=8).items
    pods = core.list_pod_for_all_namespaces(_request_timeout=8).items
    existing = {item.metadata.name for item in core.list_namespace(_request_timeout=8).items}
    node_items, node_ok = get_metrics(custom, 'nodes')
    pod_items, pod_ok = get_metrics(custom, 'pods')
    node_metrics, pod_metrics = metric_maps(node_items, True), metric_maps(pod_items)
    rows = [node_info(node, pods, pod_metrics, node_metrics) for node in nodes]
    namespaces = [{'user_id': u.id, 'username': u.username, 'namespace_name': u.namespace_name,
                   'namespace_status': u.namespace_status, 'namespace_exists': u.namespace_name in existing,
                   **aggregate_namespace(u.namespace_name, pods, pod_metrics, pod_ok)} for u in users]
    counts = Counter(p.status.phase or 'Unknown' for p in pods)
    cluster = {'node_count': len(rows), 'ready_node_count': sum(row['ready'] for row in rows),
               'not_ready_node_count': sum(not row['ready'] for row in rows), 'pod_count': len(pods),
               'active_pod_count': sum(p.status.phase not in ('Succeeded', 'Failed') for p in pods),
               'requests_estimated': any(row['requests_estimated'] for row in rows)}
    for resource, unit in [('cpu', 'millicores'), ('memory', 'bytes')]:
        for kind in ('capacity', 'allocatable', 'requests', 'usage'):
            key = f'{resource}_{kind}_{unit}'
            values = [row[key] for row in rows]
            cluster[key] = sum(values) if values and all(v is not None for v in values) else None
        cluster[f'{resource}_usage_percent'] = _percent(cluster[f'{resource}_usage_{unit}'], cluster[f'{resource}_capacity_{unit}'])
        cluster[f'{resource}_requests_percent'] = _percent(cluster[f'{resource}_requests_{unit}'], cluster[f'{resource}_allocatable_{unit}'])
    return {'collected_at': datetime.now(timezone.utc), 'metrics_available': node_ok and pod_ok,
            'metrics_message': None if node_ok and pod_ok else 'Metrics API 暂时不可用', 'cluster': cluster,
            'nodes': rows, 'namespaces': namespaces, 'pod_phase_counts': dict(counts)}


def workspace(user, namespace=None, include_node=False):
    core, custom = clients()
    name = namespace if namespace is not None else user.namespace_name
    exists = namespace_exists(core, name)
    if not exists:
        return {'username': getattr(user, 'username', None), 'namespace_name': name,
                'namespace_status': getattr(user, 'namespace_status', None), 'namespace_exists': False,
                'metrics_available': False, 'metrics_complete': False, 'pods': [], 'pod_count': 0,
                'running_pod_count': 0, 'pending_pod_count': 0, 'failed_pod_count': 0,
                'pod_phase_counts': {}, 'cpu_requests_millicores': 0, 'memory_requests_bytes': 0,
                'cpu_usage_millicores': None, 'memory_usage_bytes': None,
                'collected_at': datetime.now(timezone.utc)}
    pods = core.list_namespaced_pod(name, _request_timeout=8).items
    items, ok = get_metrics(custom, 'pods', name)
    return {'username': getattr(user, 'username', None), 'namespace_name': name,
            'namespace_status': getattr(user, 'namespace_status', None), 'namespace_exists': True,
            'metrics_available': ok, 'metrics_message': None if ok else 'Metrics API 暂时不可用',
            'collected_at': datetime.now(timezone.utc), **aggregate_namespace(name, pods, metric_maps(items), ok)}


def node_detail(name):
    core, custom = clients()
    node = core.read_node(name, _request_timeout=8)
    pods = core.list_pod_for_all_namespaces(field_selector=f'spec.nodeName={name}', _request_timeout=8).items
    node_items, node_ok = get_metrics(custom, 'nodes')
    pod_items, pod_ok = get_metrics(custom, 'pods')
    pmetrics = metric_maps(pod_items)
    return {'collected_at': datetime.now(timezone.utc), 'metrics_available': node_ok and pod_ok,
            'metrics_message': None if node_ok and pod_ok else 'Metrics API 暂时不可用',
            'node': node_info(node, pods, pmetrics, metric_maps(node_items, True)),
            'pods': [pod_info(p, pmetrics) for p in pods]}
