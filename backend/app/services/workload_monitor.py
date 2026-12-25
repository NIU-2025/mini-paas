"""Administrator workload views. All classification is server-side and fail-closed."""
from datetime import datetime, timezone
from collections import OrderedDict
from hashlib import sha256
import json
import re
from threading import Lock
from time import monotonic
from uuid import uuid4

from kubernetes import client
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models import Instance, User
from app.services.instance_lifecycle import OwnershipError, verify_ownership
from app.services.instance_service import make_instance_clients
from app.services.monitoring import kubernetes_provider as kube
from app.services.monitoring.metrics_server_provider import get_metrics, metric_maps
from app.services.monitoring.log_sanitizer import redact
from app.services.monitoring_service import pod_info

TIMEOUT = 8
MAX_OBJECTS = 10000
BAD_REASONS = {'CrashLoopBackOff', 'ImagePullBackOff', 'ErrImagePull', 'CreateContainerConfigError', 'CreateContainerError'}
_cache = OrderedDict()
_cache_lock = Lock()
SNAPSHOT_TTL = 10


def authority_fingerprint(db, actor):
    users = db.scalars(select(User).options(selectinload(User.roles)).execution_options(populate_existing=True)).all()
    instances = db.scalars(select(Instance).execution_options(populate_existing=True)).all()
    current = next((user for user in users if user.id == actor.id), None)
    if not current or current.status != 'active' or 'admin' not in _roles(current):
        raise PermissionError('administrator role required')
    value = {'actor': actor.id,
             'users': sorted((u.id, u.username, u.namespace_name, u.status, sorted(_roles(u))) for u in users),
             'instances': sorted((i.id, i.user_id, i.name, i.deployment_name, str(i.updated_at), i.creation_status,
                                  i.desired_state, i.operation_status) for i in instances)}
    return sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def page_snapshot(db, actor, token=None):
    fingerprint = authority_fingerprint(db, actor)
    if token:
        with _cache_lock:
            item = _cache.get(token)
            if item and item['actor'] == actor.id and item['fingerprint'] == fingerprint and monotonic() - item['time'] < SNAPSHOT_TTL:
                _cache.move_to_end(token)
                return item['rows'], item['missing'], item['metrics'], token, item['collected_at'], False
    rows, missing, metrics = snapshot(db, actor)
    if authority_fingerprint(db, actor) != fingerprint:
        raise RuntimeError('authorization changed while collecting snapshot')
    token = str(uuid4())
    collected = datetime.now(timezone.utc)
    with _cache_lock:
        _cache[token] = {'actor': actor.id, 'fingerprint': fingerprint, 'time': monotonic(), 'collected_at': collected,
                         'rows': rows, 'missing': missing, 'metrics': metrics}
        while len(_cache) > 4:
            _cache.popitem(last=False)
    return rows, missing, metrics, token, collected, True


def _all(method):
    rows, cursor = [], None
    while True:
        response = method(limit=500, _continue=cursor, _request_timeout=TIMEOUT)
        batch = response.items or []
        rows.extend(batch)
        next_cursor = getattr(response.metadata, '_continue', None) if response.metadata else None
        if next_cursor and (not batch or next_cursor == cursor):
            raise RuntimeError('workload snapshot pagination did not progress')
        cursor = next_cursor
        if len(rows) > MAX_OBJECTS or (len(rows) >= MAX_OBJECTS and cursor):
            raise RuntimeError('workload snapshot exceeds configured limit')
        if not cursor:
            return rows


def _controller(meta):
    return next((ref for ref in (meta.owner_references or []) if ref.controller), None)


def _roles(user):
    return {role.role_code for role in user.roles}


def classify_status(pod, now=None):
    now = now or datetime.now(timezone.utc)
    if pod.metadata.deletion_timestamp:
        return 'terminating', '终止中', None
    phase = pod.status.phase or 'Unknown'
    statuses = pod.status.container_statuses or []
    all_statuses = statuses + (pod.status.init_container_statuses or [])
    reason = next((s.state.waiting.reason for s in all_statuses if s.state and s.state.waiting and s.state.waiting.reason in BAD_REASONS), None)
    if not reason:
        reason = next((s.state.terminated.reason or 'Error' for s in all_statuses if s.state and s.state.terminated
                       and s.state.terminated.exit_code not in (None, 0)), None)
    if not reason and pod.status.reason in BAD_REASONS:
        reason = pod.status.reason
    if reason or phase == 'Failed':
        return 'abnormal', '容器异常或 Pod 失败', reason or pod.status.reason or phase
    if phase == 'Succeeded':
        return 'completed', '已完成', None
    if phase == 'Running' and statuses and len(statuses) == len(pod.spec.containers or []) and all(s.ready for s in statuses):
        return 'normal', '运行正常', None
    if phase == 'Running' and (not statuses or len(statuses) != len(pod.spec.containers or [])):
        return 'unknown', '容器状态未采集', pod.status.reason
    if phase in ('Pending', 'Running'):
        created = pod.metadata.creation_timestamp
        if created is None:
            return 'unknown', '启动时间未知', pod.status.reason
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if (now - created).total_seconds() < settings.workload_startup_grace_seconds:
            return 'starting', '启动中', pod.status.reason
        return 'abnormal', '长时间未就绪', pod.status.reason
    return 'unknown', '状态未知', pod.status.reason


def _matches_deployment(pod, instance, owner, replicasets, deployments):
    try:
        verify_ownership(pod, owner, instance)
    except OwnershipError:
        return False
    reference = _controller(pod.metadata)
    if not reference or reference.kind != 'ReplicaSet':
        return False
    rs = replicasets.get((pod.metadata.namespace, reference.name))
    deployment = deployments.get((pod.metadata.namespace, instance.deployment_name))
    if not rs or not deployment or reference.uid != rs.metadata.uid:
        return False
    parent = _controller(rs.metadata)
    if not parent or parent.kind != 'Deployment' or parent.name != instance.deployment_name or parent.uid != deployment.metadata.uid:
        return False
    try:
        verify_ownership(deployment, owner, instance)
    except OwnershipError:
        return False
    return True


def _excluded(pod, admin_ids, admin_instances, admin_namespaces):
    meta, labels = pod.metadata, pod.metadata.labels or {}
    if meta.namespace in admin_namespaces or labels.get('mini-paas.io/user-id') in admin_ids:
        return True
    if labels.get('mini-paas.io/instance-id') in admin_instances:
        return True
    ref = _controller(meta)
    names = [meta.name or '', ref.name if ref else '']
    return any(any(re.match(r'^' + re.escape(name) + r'(?:-|$)', candidate) for candidate in names)
               for name in admin_instances.values())


def snapshot(db, actor):
    users = db.scalars(select(User).options(selectinload(User.roles))).all()
    instances = db.scalars(select(Instance)).all()
    owners = {u.id: u for u in users}
    admin_ids = {str(u.id) for u in users if u.id == actor.id or 'admin' in _roles(u)}
    admin_namespaces = {u.namespace_name for u in users if str(u.id) in admin_ids and u.namespace_name}
    admin_instances = {str(i.id): i.deployment_name for i in instances if str(i.user_id) in admin_ids}
    by_id = {str(i.id): i for i in instances}
    core, apps = make_instance_clients()
    pods = _all(core.list_pod_for_all_namespaces)
    deployments = {(d.metadata.namespace, d.metadata.name): d for d in _all(apps.list_deployment_for_all_namespaces)}
    replicasets = {(r.metadata.namespace, r.metadata.name): r for r in _all(apps.list_replica_set_for_all_namespaces)}
    jobs = {(j.metadata.namespace, j.metadata.name): j for j in _all(client.BatchV1Api().list_job_for_all_namespaces)}
    metrics, available = get_metrics(client.CustomObjectsApi(), 'pods')
    metrics = metric_maps(metrics)
    platform = {x.strip() for x in settings.workload_platform_namespaces.split(',') if x.strip()}
    system = {x.strip() for x in settings.workload_system_namespaces.split(',') if x.strip()}
    user_namespaces = {u.namespace_name for u in users if u.namespace_name}
    namespace_owners = {u.namespace_name: u for u in users if u.namespace_name}
    rows, verified = [], set()
    for pod in pods:
        meta, labels = pod.metadata, pod.metadata.labels or {}
        if not meta.uid or not meta.resource_version:
            continue
        if _excluded(pod, admin_ids, admin_instances, admin_namespaces):
            continue
        instance = by_id.get(labels.get('mini-paas.io/instance-id'))
        owner = owners.get(instance.user_id) if instance else None
        confirmed = bool(owner and owner.id != actor.id and _roles(owner) == {'user'} and
                         meta.namespace == owner.namespace_name and _matches_deployment(pod, instance, owner, replicasets, deployments))
        suspect = any(k.startswith('mini-paas.io/') for k in labels) or (meta.namespace in user_namespaces)
        if confirmed:
            category = 'instances'; verified.add(instance.id)
        elif suspect:
            namespace_owner = namespace_owners.get(meta.namespace)
            if not namespace_owner or _roles(namespace_owner) != {'user'}:
                # A broken association may hide an administrator instance.
                continue
            category = 'other'
        elif meta.namespace in system:
            category = 'cluster'
        elif meta.namespace in platform:
            category = 'platform'
        else:
            category = 'other'
        state, description, reason = classify_status(pod)
        row = pod_info(pod, metrics)
        row['reason'] = redact(row['reason'], 240) if row.get('reason') else None
        for container in row['containers']:
            for key in ('reason', 'last_reason'):
                if container.get(key):
                    container[key] = redact(container[key], 240)
        specs = (pod.spec.containers or []) + (pod.spec.init_containers or [])
        for resource, unit in [('cpu', 'millicores'), ('memory', 'bytes')]:
            for kind in ('requests', 'limits'):
                if not specs or any(not getattr(spec, 'resources', None) or resource not in (getattr(spec.resources, kind, None) or {}) for spec in specs):
                    row[f'{resource}_{kind}_{unit}'] = None
        statuses = pod.status.container_statuses or []
        row['ready_count'] = sum(bool(s.ready) for s in statuses) if len(statuses) == len(pod.spec.containers or []) else None
        row['container_count'] = len(pod.spec.containers or [])
        if len(statuses) != row['container_count'] or any(s.restart_count is None for s in statuses):
            row['restart_count'] = None
        metric = metrics.get((meta.namespace, meta.name))
        row['metrics_collected_at'] = metric.get('timestamp') if metric else None
        ref = _controller(meta)
        controller = {'kind': ref.kind, 'name': ref.name} if ref else None
        if ref and ref.kind == 'ReplicaSet':
            rs = replicasets.get((meta.namespace, ref.name))
            parent = _controller(rs.metadata) if rs and ref.uid == rs.metadata.uid else None
            if parent:
                controller = {'kind': parent.kind, 'name': parent.name}
        elif ref and ref.kind == 'Job':
            job = jobs.get((meta.namespace, ref.name))
            parent = _controller(job.metadata) if job and ref.uid == job.metadata.uid else None
            if parent:
                controller = {'kind': parent.kind, 'name': parent.name}
        row.update(uid=meta.uid, resource_version=meta.resource_version, category=category, state=state, state_text=description, state_reason=redact(reason, 240) if reason else None,
                   ownership_unverified=bool(suspect and not confirmed),
                   controller=controller, pod_ip=pod.status.pod_ip,
                   owner_id=owner.id if confirmed else None, owner_name=owner.username if confirmed else None,
                   instance_id=instance.id if confirmed else None, instance_name=instance.name if confirmed else None,
                   creation_status=instance.creation_status if confirmed else None,
                   desired_state=instance.desired_state if confirmed else None,
                   operation_status=instance.operation_status if confirmed else None,
                   instance_updated_at=instance.updated_at.isoformat() if confirmed and instance.updated_at else None,
                   metrics_available=available)
        rows.append(row)
    # A labelled Pod that failed ownership checks is not evidence of a missing Pod.
    suspect_ids = {int((p.metadata.labels or {}).get('mini-paas.io/instance-id')) for p in pods
                   if str((p.metadata.labels or {}).get('mini-paas.io/instance-id', '')).isdigit()}
    deployment_ids = {(owners[i.user_id].namespace_name, i.deployment_name): i.id for i in instances if i.user_id in owners}
    for pod in pods:
        ref = _controller(pod.metadata)
        if ref and ref.kind == 'ReplicaSet':
            rs = replicasets.get((pod.metadata.namespace, ref.name))
            parent = _controller(rs.metadata) if rs and ref.uid == rs.metadata.uid else None
            if parent and parent.kind == 'Deployment':
                found = deployment_ids.get((pod.metadata.namespace, parent.name))
                if found:
                    suspect_ids.add(found)
        for candidate in (pod.metadata.name or '', ref.name if ref else ''):
            match = re.match(r'^mp-([1-9][0-9]*)(?:-|$)', candidate)
            if match:
                instance = by_id.get(match.group(1))
                owner = owners.get(instance.user_id) if instance else None
                if owner and pod.metadata.namespace == owner.namespace_name:
                    suspect_ids.add(instance.id)
    missing = [dict(id=i.id, name=i.name, owner_id=u.id, owner_name=u.username, namespace=u.namespace_name,
                    creation_status=i.creation_status, desired_state=i.desired_state, operation_status=i.operation_status,
                    instance_updated_at=i.updated_at.isoformat() if i.updated_at else None)
               for i in instances if (u := owners.get(i.user_id)) and u.id != actor.id and _roles(u) == {'user'}
               and i.id not in verified and i.id not in suspect_ids]
    return rows, missing, available


def visible_pod(db, actor, namespace, name, uid):
    authority_fingerprint(db, actor)
    rows, _, _ = snapshot(db, actor)
    row = next((r for r in rows if r['namespace'] == namespace and r['name'] == name and r['uid'] == uid), None)
    if not row:
        raise LookupError('not found')
    core, _ = make_instance_clients()
    pod = kube.read_pod(core, namespace, name)
    if pod.metadata.uid != uid or pod.metadata.resource_version != row['resource_version']:
        raise LookupError('pod changed')
    return row, pod, core


def ensure_same_pod(core, pod):
    current = kube.read_pod(core, pod.metadata.namespace, pod.metadata.name)
    if current.metadata.uid != pod.metadata.uid or current.metadata.resource_version != pod.metadata.resource_version:
        raise LookupError('pod changed')


def verify_abnormal(row, pod, core):
    uid, namespace, name = pod.metadata.uid, pod.metadata.namespace, pod.metadata.name
    if row['category'] != 'platform' or row['state'] != 'abnormal':
        raise ValueError('仅可删除当前异常的平台服务 Pod，请刷新')
    current = kube.read_pod(core, namespace, name)
    if (current.metadata.uid != uid or current.metadata.resource_version != pod.metadata.resource_version or
        classify_status(current)[0] != 'abnormal' or
        _controller(current.metadata) != _controller(pod.metadata)):
        raise ValueError('Pod 状态或归属已变化，请刷新')


def single_request_core():
    make_instance_clients()
    config = client.Configuration.get_default_copy()
    config.retries = False
    return client.CoreV1Api(client.ApiClient(config))


def delete_current_pod(core, namespace, name, uid, version):
    core.delete_namespaced_pod(name, namespace, body=client.V1DeleteOptions(
        preconditions=client.V1Preconditions(uid=uid, resource_version=version)), _request_timeout=TIMEOUT)
