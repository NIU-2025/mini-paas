from collections import Counter
from datetime import datetime, timezone
from decimal import ROUND_CEILING
from sqlalchemy import select
from app.models import Instance
from kubernetes.utils.quantity import parse_quantity
from app.services.instance_service import instance_runtime
from app.services.monitoring import kubernetes_provider as kube, prometheus_provider as prom, promql_catalog
from app.services.monitoring.kubernetes_provider import clients, namespace_exists
from app.services.monitoring.metrics_server_provider import get_metrics, metric_maps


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
    containers = (metric or {}).get('containers') or []

    def total(key, convert):
        values = [_metric_value(convert, (c.get('usage') or {}).get(key)) for c in containers]
        return sum(values) if values and None not in values else None

    return total('cpu', cpu_millicores), total('memory', memory_bytes)


def pod_info(pod, metrics):
    metric = metrics.get((pod.metadata.namespace, pod.metadata.name))
    cpu, memory = _pod_metric(metric)
    expected = {getattr(container, 'name', None) for container in pod.spec.containers or []} - {None}
    received = {item.get('name') for item in (metric.get('containers') or [])} if metric else set()
    if expected and not expected.issubset(received):
        cpu, memory = None, None
    statuses = pod.status.container_statuses or []
    containers = kube.container_states(pod)
    ready = bool(statuses) and all(s.ready for s in statuses)
    reason = next((c['reason'] for c in containers if c['reason']), getattr(pod.status, 'reason', None))
    return {'containers': containers, 'reason': reason,
            'abnormal': pod.status.phase != 'Succeeded' and (pod.status.phase != 'Running' or not ready),
            'name': pod.metadata.name, 'namespace': pod.metadata.namespace,
            'phase': pod.status.phase or 'Unknown', 'ready': ready,
            'node_name': pod.spec.node_name, 'restart_count': sum(s.restart_count or 0 for s in statuses),
            'created_at': pod.metadata.creation_timestamp, **pod_resources(pod),
            'cpu_usage_millicores': cpu, 'memory_usage_bytes': memory}


def aggregate_namespace(namespace, pods, metrics, metrics_available):
    selected = [p for p in pods if p.metadata.namespace == namespace]
    rows = [pod_info(p, metrics) for p in selected]
    active = [p for p in rows if p['phase'] not in ('Succeeded', 'Failed')]
    running = [p for p in rows if p['phase'] == 'Running']
    rows.sort(key=lambda p: not p['abnormal'])
    cpu_ok = metrics_available and all(p['cpu_usage_millicores'] is not None for p in running)
    memory_ok = metrics_available and all(p['memory_usage_bytes'] is not None for p in running)
    complete = cpu_ok and memory_ok
    counts = Counter(p['phase'] for p in rows)
    return {'pod_count': len(rows), 'running_pod_count': counts['Running'], 'pending_pod_count': counts['Pending'],
            'failed_pod_count': counts['Failed'], 'pod_phase_counts': dict(counts),
            'cpu_requests_millicores': sum(p['cpu_requests_millicores'] for p in active),
            'memory_requests_bytes': sum(p['memory_requests_bytes'] for p in active),
            'requests_estimated': any(p['requests_estimated'] for p in active),
            'cpu_usage_millicores': sum(p['cpu_usage_millicores'] for p in running) if cpu_ok else None,
            'memory_usage_bytes': sum(p['memory_usage_bytes'] for p in running) if memory_ok else None,
            'abnormal_pod_count': sum(p['abnormal'] for p in rows), 'restart_count': sum(p['restart_count'] for p in rows),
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
    result = {'name': name, 'conditions': kube.conditions(node), 'internal_ip': next((a.address for a in node.status.addresses or [] if a.type == 'InternalIP'), None),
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


def _sources(metrics_ok, complete, warnings=None):
    warnings = list(warnings or [])
    sources = {'kubernetes': {'status': 'partial' if warnings else 'available'},
               'metrics_server': {'status': 'unavailable' if not metrics_ok else 'available' if complete else 'partial'}}
    if not complete:
        warnings.append('部分实时指标缺失' if metrics_ok else 'Metrics Server 暂不可用')
    return {'sources': sources, 'warnings': warnings, 'status': 'partial' if warnings else 'available',
            'source': 'kubernetes,metrics_server'}


def overview(users):
    core, custom = clients()
    nodes, pods, existing = kube.cluster_snapshot(core)
    warnings = []
    try:
        pending = kube.pending_claims(core)
    except Exception:
        pending = None
        warnings.append('PVC 状态不可用')
    node_items, node_ok = get_metrics(custom, 'nodes')
    pod_items, pod_ok = get_metrics(custom, 'pods')
    node_metrics, pod_metrics = metric_maps(node_items, True), metric_maps(pod_items)
    rows = [node_info(node, pods, pod_metrics, node_metrics) for node in nodes]
    namespaces = [{'user_id': u.id, 'username': u.username, 'namespace_name': u.namespace_name,
                   'namespace_status': u.namespace_status, 'namespace_exists': u.namespace_name in existing,
                   **aggregate_namespace(u.namespace_name, pods, pod_metrics, pod_ok)} for u in users]
    counts = Counter(p.status.phase or 'Unknown' for p in pods)
    abnormal = [row for p in pods if (row := pod_info(p, pod_metrics))['abnormal']]
    cluster = {'abnormal_pod_count': len(abnormal), 'node_count': len(rows), 'ready_node_count': sum(row['ready'] for row in rows),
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
    complete = node_ok and pod_ok and all(row['cpu_usage_millicores'] is not None and
        row['memory_usage_bytes'] is not None for row in rows) and all(ns['metrics_complete'] for ns in namespaces)
    return {**_sources(node_ok or pod_ok, complete, warnings), 'abnormal_pods': abnormal, 'pending_pvcs': pending,
            'collected_at': datetime.now(timezone.utc), 'metrics_available': node_ok and pod_ok,
            'metrics_message': None if node_ok and pod_ok else 'Metrics API 暂时不可用', 'cluster': cluster,
            'nodes': rows, 'namespaces': namespaces, 'pod_phase_counts': dict(counts)}


def workspace(user, namespace=None, include_node=False, db=None):
    core, custom = clients()
    name = namespace if namespace is not None else user.namespace_name
    if not name:
        raise PermissionError()
    exists = namespace_exists(core, name)
    if not exists:
        return {**_sources(False, False), 'abnormal_pod_count': 0, 'restart_count': 0,
                'username': getattr(user, 'username', None), 'namespace_name': name,
                'namespace_status': getattr(user, 'namespace_status', None), 'namespace_exists': False,
                'metrics_available': False, 'metrics_complete': False, 'pods': [], 'pod_count': 0,
                'running_pod_count': 0, 'pending_pod_count': 0, 'failed_pod_count': 0,
                'pod_phase_counts': {}, 'cpu_requests_millicores': 0, 'memory_requests_bytes': 0,
                'cpu_usage_millicores': None, 'memory_usage_bytes': None,
                'collected_at': datetime.now(timezone.utc)}
    pods = kube.namespace_pods(core, name)
    if namespace is None and db is not None:
        instances = {str(i.id): i for i in db.scalars(select(Instance).where(Instance.user_id == user.id)).all()}
        verified = []
        for pod in pods:
            instance = instances.get((pod.metadata.labels or {}).get('mini-paas.io/instance-id'))
            try:
                kube.check_owner(pod, user, instance)
            except PermissionError:
                continue
            verified.append(pod)
        pods = verified
    items, ok = get_metrics(custom, 'pods', name)
    summary = aggregate_namespace(name, pods, metric_maps(items), ok)
    # This cluster exposes PVC binding state but no kubelet_volume_stats_* samples.
    summary['pvc_usage'] = {'status': 'unavailable', 'used_bytes': None, 'reason': '未采集 PVC 实际用量'}
    return {**_sources(ok, summary['metrics_complete']), 'username': getattr(user, 'username', None), 'namespace_name': name,
            'namespace_status': getattr(user, 'namespace_status', None), 'namespace_exists': True,
            'metrics_available': ok, 'metrics_message': None if ok else 'Metrics API 暂时不可用',
            'collected_at': datetime.now(timezone.utc), **summary}


def node_detail(name):
    core, custom = clients()
    node, pods = kube.node_snapshot(core, name)
    node_items, node_ok = get_metrics(custom, 'nodes')
    pod_items, pod_ok = get_metrics(custom, 'pods')
    pmetrics = metric_maps(pod_items)
    detail = node_info(node, pods, pmetrics, metric_maps(node_items, True))
    items = [pod_info(p, pmetrics) for p in pods]
    complete = (node_ok and pod_ok and detail['cpu_usage_millicores'] is not None and detail['memory_usage_bytes'] is not None
                and all(p['cpu_usage_millicores'] is not None and p['memory_usage_bytes'] is not None
                        for p in items if p['phase'] == 'Running'))
    return {**_sources(node_ok or pod_ok, complete), 'collected_at': datetime.now(timezone.utc),
            'metrics_available': node_ok and pod_ok,
            'metrics_message': None if node_ok and pod_ok else 'Metrics API 暂时不可用',
            'node': detail, 'pods': items}



def result(kind, name, data, *, source='kubernetes', warnings=None, collected=None):
    status = 'unavailable' if data is None else 'partial' if warnings else 'available'
    return {'status': status, 'source': source, 'resource': {'type': kind, 'name': name},
            'collected_at': collected or datetime.now(timezone.utc), 'warnings': warnings or [], 'data': data}


def node_history(time_range, node=None):
    resource = {'type': 'node', 'name': node} if node else {'type': 'cluster', 'name': 'cluster'}
    return prom.history(promql_catalog.node_queries(node), time_range, resource)


def workspace_history(db, user, time_range, instance_id=None):
    # Resolve historical deployments from DB ownership, including stopped instances.
    stmt = select(Instance).where(Instance.user_id == user.id)
    if instance_id is not None:
        stmt = stmt.where(Instance.id == instance_id)
    instances = db.scalars(stmt).all()
    if (instance_id is not None and not instances) or any(
            i.user_id != user.id or i.deployment_name != f'mp-{i.id}' or
            (instance_id is not None and i.id != instance_id) for i in instances):
        raise PermissionError()
    resource = {'type': 'instance', 'name': str(instance_id)} if instance_id is not None else {
        'type': 'workspace', 'name': user.namespace_name}
    if not instances:
        return {**result('workspace', user.namespace_name, None, source='prometheus',
                         warnings=['当前工作空间暂无实例，创建并启动实例后可查看资源趋势']),
                'status': 'no_data', 'time_range': time_range, 'point_count': 0}
    queries = promql_catalog.workload_queries(user.namespace_name, deployments=[i.deployment_name for i in instances])
    return prom.history(queries, time_range, resource)


def targets_health():
    try:
        data, partial, collected = prom.targets()
        return result('targets', 'prometheus', data, source='prometheus', collected=collected,
                      warnings=['采集目标数据不完整'] if partial else [])
    except Exception as exc:
        import httpx
        info=result('targets', 'prometheus', None, source='prometheus', warnings=['采集目标暂不可用'])
        if isinstance(exc,(TimeoutError,httpx.TimeoutException)):
            info['reason_code']='PROM_TIMEOUT'
        elif isinstance(exc,httpx.NetworkError):
            info['reason_code']='PROM_NETWORK'
        return info


def node_disks():
    try:
        data, partial, collected = prom.disk_usage()
        return result('nodes', 'root', data or None, source='prometheus', collected=collected,
                      warnings=['部分根分区指标缺失'] if partial or not data or None in data.values() else [])
    except Exception:
        return result('nodes', 'root', None, source='prometheus', warnings=['根分区指标暂不可用'])


def cluster_pods(limit):
    core, _ = clients()
    pods, truncated = kube.list_pods(core, limit)
    return pod_report(pods,truncated)


def pod_report(pods,truncated):
    rows = [{'name': p.metadata.name, 'namespace': p.metadata.namespace, 'phase': p.status.phase,
             'node_name': p.spec.node_name} for p in pods]
    return result('cluster', 'pods', {'items': rows, 'truncated': truncated})


def instance_detail(owner, instance):
    core, _ = clients()
    pods = kube.owned_pods(core, owner, instance)
    return instance_runtime(instance, pods)


def instance_diagnostics(owner, instance, action, tail_lines=100):
    core, _ = clients()
    pods = kube.owned_pods(core, owner, instance)
    if not pods:
        return result('instance', str(instance.id), None, warnings=['当前实例没有可查询的 Pod'])
    if action == 'logs':
        return _pod_data(core, pods[0], action, 'workload', tail_lines)
    events = [dict(event, pod=p.metadata.name) for p in pods[:10] for event in kube.events(core, p)]
    return result('instance', str(instance.id), events[:100])


def _pod_data(core, pod, action, container=None, tail_lines=100, time_range='1h'):
    name, namespace = pod.metadata.name, pod.metadata.namespace
    if action == 'metrics':
        queries = promql_catalog.workload_queries(namespace, pod=name)
        return prom.history(queries, time_range, {'type': 'pod', 'name': name})
    if action == 'events':
        data = kube.events(core, pod)
    elif action == 'logs':
        data = kube.logs(core, pod, container, tail_lines)
    else:
        raise ValueError('unknown query')
    return result('pod', name, data, warnings=['仅返回最近部分日志'] if action == 'logs' and data['truncated'] else [])


def workspace_pod(db, user, name, action, **options):
    if not user.namespace_name:
        raise PermissionError()
    core, _ = clients()
    pod = kube.read_pod(core, user.namespace_name, name)
    identifier = (pod.metadata.labels or {}).get('mini-paas.io/instance-id', '')
    if not identifier.isdecimal():
        raise PermissionError()
    kube.check_owner(pod, user, db.get(Instance, int(identifier)))
    return _pod_data(core, pod, action, **options)


def admin_pod(namespace, name, action, *, component=False, **options):
    if component and namespace != 'kube-system':
        raise PermissionError()
    core, _ = clients()
    pod = kube.read_pod(core, namespace, name)
    component_name = kube.component_name(pod)
    if component and not component_name:
        raise PermissionError()
    if action == 'logs' and component_name and namespace != 'kube-system':
        raise PermissionError()
    return _pod_data(core, pod, action, **options)


def node_events(name):
    core, _ = clients()
    return result('node', name, kube.node_events(core, name))


def components_health():
    core, _ = clients()
    data, warnings = kube.components(core)
    if any(item['healthy'] is None for item in data):
        warnings.append('部分组件未发现或状态未知')
    return result('cluster', 'components', data, warnings=warnings)
