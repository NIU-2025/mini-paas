"""Bounded storage inventory and explicit, constrained usage sampling."""
from collections import OrderedDict
from datetime import datetime, timezone
from threading import BoundedSemaphore, Lock
from time import monotonic, time
import math
from kubernetes import client
from kubernetes.stream import stream
from kubernetes.client.exceptions import ApiException
from app.core.config import settings
from app.services.instance_service import make_instance_clients
from app.services.monitoring import prometheus_provider as prom, promql_catalog
from app.services.monitoring_service import memory_bytes
from app.services.workload_monitor import _all, TIMEOUT

_lock = Lock()
_slots = BoundedSemaphore(2)
_cache = OrderedDict()
_active = set()
_attempts = OrderedDict()
MAX_CACHED_SAMPLES = 10000


def quantity(value):
    try: return memory_bytes(value) if value is not None else None
    except (ValueError, TypeError, ArithmeticError): return None


def cached(namespace, name, uid):
    with _lock:
        row = _cache.get((namespace, name, uid))
        if row:
            remaining = settings.workload_storage_cache_seconds - (monotonic() - row[0])
            if remaining > 0:
                if row[1].get('status') == 'unavailable':
                    return {**row[1], 'retry_after_seconds': max(1, math.ceil(remaining))}
                return row[1]
    return None


def save(namespace, name, uid, result):
    with _lock:
        _cache[(namespace, name, uid)] = (monotonic(), result)
        _cache.move_to_end((namespace, name, uid))
        while len(_cache) > MAX_CACHED_SAMPLES: _cache.popitem(last=False)
    return result


def volume_metrics(namespace, name, created_at=None):
    scope = f'namespace={promql_catalog.label(namespace)},persistentvolumeclaim={promql_catalog.label(name)}'
    def samples(metric):
        data, warned, _ = prom._get('query', query=f'{metric}{{{scope}}}')
        ages, warned2, _ = prom._get('query', query=f'timestamp({metric}{{{scope}}})')
        if warned or warned2 or data.get('resultType') != 'vector' or ages.get('resultType') != 'vector': return None
        def mapped(result):
            return {tuple(sorted((k, v) for k, v in x.get('metric', {}).items() if k != '__name__')): x.get('value', [None, None])[1] for x in result}
        values, stamps = mapped(data['result']), mapped(ages['result'])
        if not values or len(values) != len(data['result']) or values.keys() != stamps.keys(): return None
        items = []
        for key, raw in values.items():
            labels = dict(key)
            value, stamp = prom.number(raw), prom.number(stamps[key])
            if labels.get('namespace') != namespace or labels.get('persistentvolumeclaim') != name or value is None or value < 0 or stamp is None or not 0 <= time()-stamp <= 300: return None
            items.append((value, stamp))
        # Duplicate reporters are usable only when their values agree exactly.
        if len({v for v, _ in items}) != 1: return None
        return items[0][0], min(t for _, t in items), frozenset(values)
    try:
        used, capacity = samples('kubelet_volume_stats_used_bytes'), samples('kubelet_volume_stats_capacity_bytes')
        if not used or not capacity or capacity[0] <= 0 or used[2] != capacity[2] or abs(used[1]-capacity[1]) > 60: return None
        if created_at and min(used[1],capacity[1]) < created_at.timestamp(): return None
        return {'status':'available', 'source':'卷指标', 'used_bytes':used[0], 'capacity_bytes':capacity[0],
                'collected_at':datetime.fromtimestamp(min(used[1], capacity[1]), timezone.utc).isoformat()}
    except Exception: return None


def pod_claims(core, pod):
    """Read only the claims referenced by this already-authorized Pod."""
    names = {}
    for volume in pod.spec.volumes or []:
        if volume.persistent_volume_claim:
            names.setdefault(volume.persistent_volume_claim.claim_name, set()).add(volume.name)
    result = []
    for name, volume_names in names.items():
        claim = core.read_namespaced_persistent_volume_claim(name, pod.metadata.namespace, _request_timeout=TIMEOUT)
        volume = None
        if claim.status.phase == 'Bound' and claim.spec.volume_name:
            volume = core.read_persistent_volume(claim.spec.volume_name, _request_timeout=TIMEOUT)
        ref = volume.spec.claim_ref if volume else None
        bound = bool(claim.metadata.uid and volume and volume.metadata.uid and ref and ref.uid == claim.metadata.uid
                     and ref.namespace == pod.metadata.namespace and ref.name == name)
        mounts = []
        for container in (pod.spec.containers or []) + (pod.spec.init_containers or []):
            for mount in container.volume_mounts or []:
                if mount.name in volume_names and mount.mount_path:
                    mounts.append({'container':container.name, 'path':mount.mount_path,
                                   'sub_path':bool(mount.sub_path or mount.sub_path_expr)})
        sample = cached(pod.metadata.namespace,name,claim.metadata.uid) if bound else None
        result.append({'name':name, 'namespace':pod.metadata.namespace, 'uid':claim.metadata.uid,
                       'phase':claim.status.phase or 'Unknown', 'pv_name':claim.spec.volume_name,
                       'bound_verified':bound, 'mounts':mounts,
                       'request_bytes':quantity((claim.spec.resources.requests or {}).get('storage')) if claim.spec.resources else None,
                       'bound_capacity_bytes':quantity((claim.status.capacity or {}).get('storage')),
                       'usage':sample if sample and sample.get('status') == 'available' else None,
                       'sample_status':sample.get('status') if sample else None,
                       'sample_retry_after_seconds':sample.get('retry_after_seconds') if sample else None})
    return result


def inventory():
    core, _ = make_instance_clients()
    claims = _all(core.list_persistent_volume_claim_for_all_namespaces)
    volumes = _all(core.list_persistent_volume)
    pods = _all(core.list_pod_for_all_namespaces)
    refs = {}
    for pod in pods:
        for volume in pod.spec.volumes or []:
            pvc = volume.persistent_volume_claim
            if pvc:
                refs.setdefault((pod.metadata.namespace, pvc.claim_name), []).append({'name':pod.metadata.name, 'uid':pod.metadata.uid})
    by_volume = {v.metadata.name:v for v in volumes}
    pvc_rows = []
    for claim in claims:
        ns, name = claim.metadata.namespace, claim.metadata.name
        volume = by_volume.get(claim.spec.volume_name)
        bound = bool(claim.metadata.uid and claim.status.phase == 'Bound' and volume and volume.metadata.uid and volume.spec.claim_ref and
                     volume.spec.claim_ref.uid == claim.metadata.uid and volume.spec.claim_ref.namespace == ns and volume.spec.claim_ref.name == name)
        sample = cached(ns,name,claim.metadata.uid) if bound else None
        pvc_rows.append({'name':name, 'namespace':ns, 'uid':claim.metadata.uid, 'phase':claim.status.phase or 'Unknown',
            'request_bytes':quantity((claim.spec.resources.requests or {}).get('storage')) if claim.spec.resources else None,
            'bound_capacity_bytes':quantity((claim.status.capacity or {}).get('storage')),
            'storage_class':claim.spec.storage_class_name, 'pv_name':claim.spec.volume_name, 'bound_verified':bound,
            'pods':refs.get((ns,name), []), 'access_modes':claim.spec.access_modes or [], 'created_at':claim.metadata.creation_timestamp,
            'usage':sample if sample and sample.get('status') == 'available' else None,
            'sample_status':sample.get('status') if sample else None,
            'sample_retry_after_seconds':sample.get('retry_after_seconds') if sample else None, '_ownership_labels':claim.metadata.labels or {}})
    by_claim = {(r['namespace'],r['name']):r for r in pvc_rows}
    pv_rows = []
    for volume in volumes:
        spec, meta = volume.spec, volume.metadata
        ref = spec.claim_ref
        claim = by_claim.get((ref.namespace,ref.name)) if ref else None
        valid = bool(claim and claim['bound_verified'] and claim['pv_name']==meta.name)
        pv_rows.append({'name':meta.name,'uid':meta.uid,'phase':volume.status.phase or 'Unknown',
            'capacity_bytes':quantity((spec.capacity or {}).get('storage')), 'storage_class':spec.storage_class_name,
            'claim_namespace':ref.namespace if ref else None, 'claim_name':ref.name if ref else None,
            'reclaim_policy':spec.persistent_volume_reclaim_policy, 'access_modes':spec.access_modes or [],
            'node_affinity':client.ApiClient().sanitize_for_serialization(spec.node_affinity),
            'volume_source':next((key for key in ('csi','nfs','local','host_path','aws_elastic_block_store','gce_persistent_disk','iscsi') if getattr(spec,key,None) is not None), '其他/未知'),
            'created_at':meta.creation_timestamp, 'pods':claim['pods'] if valid else [],
            'claim_uid':claim['uid'] if valid else None,
            'sample_status':claim['sample_status'] if valid else None,
            'sample_retry_after_seconds':claim['sample_retry_after_seconds'] if valid else None,
            'claim_usage_source':claim['usage']['source'] if valid and claim['usage'] else None,
            'usage':claim['usage'] if valid and claim['usage'] and claim['usage']['source']=='卷指标' else None})
    return core, pvc_rows, pv_rows, pods


def _claim_for_scan(core, namespace, name, uid):
    pvc = core.read_namespaced_persistent_volume_claim(name, namespace, _request_timeout=TIMEOUT)
    if pvc.metadata.uid != uid: raise LookupError('PVC 不存在或已变化')
    if pvc.status.phase != 'Bound' or not pvc.spec.volume_name: raise ValueError('PVC 尚未可靠绑定')
    pv = core.read_persistent_volume(pvc.spec.volume_name, _request_timeout=TIMEOUT)
    ref = pv.spec.claim_ref
    if not pv.metadata.uid or not ref or ref.uid != uid or ref.namespace != namespace or ref.name != name:
        raise ValueError('PVC 尚未可靠绑定')
    return {'pv_name':pvc.spec.volume_name, 'created_at':pvc.metadata.creation_timestamp,
            'request_bytes':quantity((pvc.spec.resources.requests or {}).get('storage')) if pvc.spec.resources else None}


def _scan_once(namespace, name, uid):
    core, _ = make_instance_clients()
    claim = _claim_for_scan(core, namespace, name, uid)
    metric = volume_metrics(namespace, name, claim['created_at'])
    if metric:
        current_claim = core.read_namespaced_persistent_volume_claim(name,namespace,_request_timeout=TIMEOUT)
        current_volume = core.read_persistent_volume(claim['pv_name'],_request_timeout=TIMEOUT)
        ref = current_volume.spec.claim_ref
        if (current_claim.metadata.uid != uid or current_claim.status.phase != 'Bound' or
            current_claim.spec.volume_name != claim['pv_name'] or not ref or ref.uid != uid or
            ref.namespace != namespace or ref.name != name):
            raise RuntimeError('PVC 绑定已变化，请刷新')
        return metric
    pods = _all(lambda **kwargs: core.list_namespaced_pod(namespace, **kwargs))
    for pod in pods:
        if pod.metadata.namespace != namespace or pod.status.phase != 'Running': continue
        names = {v.name for v in (pod.spec.volumes or []) if v.persistent_volume_claim and v.persistent_volume_claim.claim_name == name}
        running = {s.name for s in (pod.status.container_statuses or []) if s.state and s.state.running}
        for container in pod.spec.containers or []:
            if container.name not in running: continue
            mounts = container.volume_mounts or []
            for mount in mounts:
                path = mount.mount_path
                if mount.name not in names or not path or not path.startswith('/') or mount.sub_path or mount.sub_path_expr: continue
                if any(other is not mount and other.mount_path and (other.mount_path == path or other.mount_path.startswith(path.rstrip('/') + '/')) for other in mounts): continue
                current = core.read_namespaced_pod(pod.metadata.name, namespace, _request_timeout=TIMEOUT)
                if current.metadata.uid != pod.metadata.uid or current.metadata.resource_version != pod.metadata.resource_version: continue
                fresh_claim = core.read_namespaced_persistent_volume_claim(name, namespace, _request_timeout=TIMEOUT)
                if fresh_claim.metadata.uid != uid or fresh_claim.status.phase != 'Bound' or fresh_claim.spec.volume_name != claim['pv_name']:
                    raise RuntimeError('PVC 状态已变化，请刷新')
                # timeout must exist remotely; otherwise no scan is started. Never invoke a shell.
                seconds = settings.workload_storage_scan_timeout_seconds
                ws = stream(core.connect_get_namespaced_pod_exec, pod.metadata.name, namespace,
                    container=container.name, command=['timeout', '-k', '2', str(seconds), 'du', '-s', '-B1', '-x', '--', path],
                    stderr=True, stdin=False, stdout=True, tty=False, _preload_content=False, _request_timeout=seconds+5)
                try:
                    output = ''; errors = ''; deadline = monotonic()+seconds+5
                    while ws.is_open() and monotonic() < deadline:
                        ws.update(timeout=1)
                        if ws.peek_stdout(): output += ws.read_stdout()
                        if ws.peek_stderr(): errors += ws.read_stderr()
                        if len(output)+len(errors)>4096: raise ValueError('采集输出异常')
                    if ws.is_open(): raise TimeoutError()
                    if ws.returncode != 0: raise ValueError('目录采集失败或所需工具不可用')
                    first = output.split('\t',1)
                    if len(first)!=2 or not first[0].strip().isdigit(): raise ValueError('目录采集输出无法解析')
                    final_claim = core.read_namespaced_persistent_volume_claim(name, namespace, _request_timeout=TIMEOUT)
                    final_pod = core.read_namespaced_pod(pod.metadata.name, namespace, _request_timeout=TIMEOUT)
                    if final_claim.metadata.uid != uid or final_claim.status.phase != 'Bound' or final_claim.spec.volume_name != claim['pv_name'] or final_pod.metadata.uid != pod.metadata.uid:
                        raise RuntimeError('采集期间 PVC 或 Pod 已变化')
                    result = {'status':'available','source':'挂载目录估算', 'used_bytes':int(first[0]),
                              'capacity_bytes':claim['request_bytes'], 'collected_at':datetime.now(timezone.utc).isoformat()}
                    return result
                finally: ws.close()
    raise ValueError('没有可安全采集的完整挂载')


def scan(namespace, name, uid):
    # Successful and unsuccessful samples both expire after the configured cache TTL.
    previous = cached(namespace, name, uid)
    if previous is not None:
        return previous
    key = (namespace, name, uid)
    with _lock:
        # Recheck under the lock so concurrent requests never restart a finished scan.
        entry = _cache.get(key)
        if entry and monotonic() - entry[0] < settings.workload_storage_cache_seconds:
            if entry[1].get('status') == 'unavailable':
                remaining = settings.workload_storage_cache_seconds - (monotonic() - entry[0])
                return {**entry[1], 'retry_after_seconds': max(1, math.ceil(remaining))}
            return entry[1]
        if key in _active or monotonic() - _attempts.get(key, -1e10) < 30:
            raise RuntimeError('该 PVC 正在采集或重试过于频繁')
        _active.add(key)
        _attempts[key] = monotonic()
        _attempts.move_to_end(key)
        while len(_attempts) > 256:
            _attempts.popitem(last=False)
    if not _slots.acquire(blocking=False):
        with _lock:
            _active.discard(key)
            _attempts.pop(key, None)
        raise RuntimeError('采集繁忙，请稍后重试')
    try:
        for _ in range(2):
            try:
                return save(namespace, name, uid, _scan_once(namespace, name, uid))
            except Exception:
                # Container/API errors can include sensitive runtime details. Never return them to the UI.
                pass
        return save(namespace, name, uid, {'status':'unavailable', 'retry_after_seconds':settings.workload_storage_cache_seconds})
    finally:
        _slots.release()
        with _lock:
            _active.discard(key)


def associate_owners(db, claims, volumes):
    from sqlalchemy import select
    from app.models import Instance, User
    mapping = {(user.namespace_name, instance.pvc_name):(instance,user) for instance,user in db.execute(
        select(Instance,User).join(User,Instance.user_id == User.id)).all() if user.namespace_name and instance.pvc_name}
    for claim in claims:
        match = mapping.get((claim['namespace'],claim['name']))
        labels = claim.pop('_ownership_labels', {})
        if match and all(labels.get(key) == value for key,value in {
            'app.kubernetes.io/managed-by':'mini-paas','mini-paas.io/managed-by':'mini-paas',
            'mini-paas.io/user-id':str(match[1].id),'mini-paas.io/instance-id':str(match[0].id)}.items()):
            claim.update(instance_id=match[0].id, instance_name=match[0].name, owner_id=match[1].id, owner_name=match[1].username)
    by_claim = {(c['namespace'],c['name']):c for c in claims if c['bound_verified']}
    for volume in volumes:
        claim = by_claim.get((volume['claim_namespace'],volume['claim_name']))
        if claim and claim['pv_name']==volume['name']:
            volume.update({key:claim[key] for key in ('instance_id','instance_name','owner_id','owner_name') if key in claim})
