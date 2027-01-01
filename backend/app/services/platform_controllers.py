"""Allowlisted platform controller access and optimistic, minimal JSON patches."""
from datetime import datetime, timezone
import copy
import json
import yaml
from kubernetes import client
from app.core.config import settings
from app.models import User
from sqlalchemy import select
from app.services.workload_monitor import _all, TIMEOUT

KINDS = {'Deployment': ('apps/v1', client.AppsV1Api, 'deployment'),
         'StatefulSet': ('apps/v1', client.AppsV1Api, 'stateful_set'),
         'CronJob': ('batch/v1', client.BatchV1Api, 'cron_job'),
         'Job': ('batch/v1', client.BatchV1Api, 'job')}
MAX_YAML = 256 * 1024


class UniqueSafeLoader(yaml.SafeLoader):
    pass


def _unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str):
            raise ValueError('YAML 键必须是字符串')
        if key in mapping:
            raise ValueError('YAML 不允许重复字段')
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def permitted(db, kind, namespace, name, *, obj=None, parents=None, namespace_checked=False):
    platform = {x.strip() for x in settings.workload_platform_namespaces.split(',') if x.strip()}
    system = {x.strip() for x in settings.workload_system_namespaces.split(',') if x.strip()}
    allowed = {tuple(x.strip().split(':', 1)) for x in settings.workload_controller_allowlist.split(',') if ':' in x}
    if kind not in KINDS or namespace not in platform or namespace in system:
        return False
    # A workspace namespace must never become editable by changing the platform setting.
    if not namespace_checked and db.scalar(select(User.id).where(User.namespace_name == namespace).limit(1)) is not None:
        return False
    if (kind, name) in allowed: return True
    if kind != 'Job': return False
    try:
        if obj is not None and parents is not None:
            ref = next((r for r in (obj.metadata.owner_references or []) if r.controller and r.kind == 'CronJob'), None)
            return bool(ref and ('CronJob',ref.name) in allowed and ref.uid and parents.get(ref.name) == ref.uid)
        batch, _ = api('Job')
        job = batch.read_namespaced_job(name, namespace, _request_timeout=TIMEOUT)
        ref = next((r for r in (job.metadata.owner_references or []) if r.controller and r.kind == 'CronJob'), None)
        if not ref or ('CronJob', ref.name) not in allowed: return False
        parent = batch.read_namespaced_cron_job(ref.name, namespace, _request_timeout=TIMEOUT)
        return bool(ref.uid and ref.uid == parent.metadata.uid)
    except Exception: return False


def api(kind):
    _, cls, resource = KINDS[kind]
    # Standalone recovery workers may not have created any clients yet.
    from app.services.namespace_service import make_clients
    make_clients()
    config = client.Configuration.get_default_copy()
    config.retries = False
    obj = cls(client.ApiClient(config))
    return obj, resource


def read(db, kind, namespace, name):
    if not permitted(db, kind, namespace, name):
        raise LookupError('控制器不在允许范围')
    obj, resource = api(kind)
    return getattr(obj, 'read_namespaced_' + resource)(name, namespace, _request_timeout=TIMEOUT)


def terminal(obj):
    return any(c.type in ('Complete', 'Failed') and c.status == 'True' for c in (getattr(getattr(obj, 'status', None), 'conditions', None) or []))


def editable_document(obj, kind):
    doc = copy.deepcopy(obj) if isinstance(obj, dict) else client.ApiClient().sanitize_for_serialization(obj)
    doc['apiVersion'], doc['kind'] = KINDS[kind][0], kind
    doc.pop('status', None)
    doc.get('metadata', {}).pop('managedFields', None)
    return doc


def raw_document(kind, namespace, name, obj):
    # Typed Kubernetes models may silently discard fields added by newer clusters.
    # Read the unmodified API JSON so array edits preserve fields unknown to this client.
    api_client, resource = api(kind)
    response = getattr(api_client, 'read_namespaced_' + resource)(name, namespace,
        _preload_content=False, _request_timeout=TIMEOUT)
    try:
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024: raise ValueError('控制器对象超过大小限制')
        result = json.loads(data)
    finally: response.close()
    meta = result.get('metadata', {})
    if (meta.get('name') != name or meta.get('namespace') != namespace or
        meta.get('uid') != obj.metadata.uid or meta.get('resourceVersion') != obj.metadata.resource_version):
        raise RuntimeError('控制器已变化，请重新加载')
    return editable_document(result,kind)


def parse_yaml(value):
    if len(value.encode('utf-8')) > MAX_YAML:
        raise ValueError('YAML 超过大小限制')
    try:
        documents = list(yaml.load_all(value, Loader=UniqueSafeLoader))
    except (yaml.YAMLError, RecursionError):
        raise ValueError('YAML 语法错误') from None
    if len(documents) != 1 or not isinstance(documents[0], dict):
        raise ValueError('需要单个 YAML 对象')
    seen = set()
    def validate(item, depth=0):
        if depth > 50:
            raise ValueError('YAML 嵌套过深')
        if isinstance(item, (dict, list)):
            if id(item) in seen:
                raise ValueError('不支持 YAML 引用')
            seen.add(id(item))
            if isinstance(item, dict) and any(not isinstance(k, str) for k in item):
                raise ValueError('YAML 键必须是字符串')
            for child in (item.values() if isinstance(item, dict) else item): validate(child, depth + 1)
    validate(documents[0])
    try: json.dumps(documents[0], allow_nan=False)
    except (TypeError, ValueError, RecursionError): raise ValueError('YAML 包含不支持的数据类型') from None
    return documents[0]


def same_value(old, new):
    if type(old) is not type(new): return False
    if isinstance(old, dict):
        return old.keys() == new.keys() and all(same_value(old[k], new[k]) for k in old)
    if isinstance(old, list):
        return len(old) == len(new) and all(same_value(a, b) for a, b in zip(old, new))
    return old == new


def changes(old, new, path='/spec'):
    if isinstance(old, dict) and isinstance(new, dict):
        result = []
        escape = lambda x: x.replace('~', '~0').replace('/', '~1')
        for key in sorted(old.keys() - new.keys()): result.append({'op': 'remove', 'path': path + '/' + escape(key)})
        for key in sorted(new.keys() - old.keys()): result.append({'op': 'add', 'path': path + '/' + escape(key), 'value': new[key]})
        for key in sorted(old.keys() & new.keys()): result += changes(old[key], new[key], path + '/' + escape(key))
        return result
    return [] if same_value(old, new) else [{'op': 'replace', 'path': path, 'value': new}]


def semantic_changes(old, new):
    """Explain the actual object change without changing JSON Patch semantics."""
    result = []
    missing = object()

    def escape(key):
        return str(key).replace('~', '~0').replace('/', '~1')

    def add(kind, path, before=missing, after=missing, label=None, after_path=None):
        if len(result) >= 2000:
            raise ValueError('差异超过 2000 项，无法完整预览，请缩小本次修改范围')
        result.append({'type': kind, 'path': path, 'after_path': after_path or path, 'label': label,
                       'before_present': before is not missing, 'after_present': after is not missing,
                       'before': None if before is missing else before,
                       'after': None if after is missing else after})

    def names(items):
        if not items or not all(isinstance(x, dict) and isinstance(x.get('name'), str) and x['name'] for x in items):
            return None
        values = [x['name'] for x in items]
        return values if len(values) == len(set(values)) else None

    def walk(a, b, path, label=None, after_path=None):
        after_path = after_path or path
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(a.keys() | b.keys()):
                p = path + '/' + escape(key)
                q = after_path + '/' + escape(key)
                if key not in a: add('add', q, after=b[key], label=label)
                elif key not in b: add('remove', p, before=a[key], label=label)
                else: walk(a[key], b[key], p, label, q)
            return
        if isinstance(a, list) and isinstance(b, list):
            if same_value(a, b):
                return
            old_names, new_names = names(a), names(b)
            key = path.rsplit('/', 1)[-1]
            if key in ('containers', 'initContainers', 'env', 'volumeMounts') and old_names is not None and new_names is not None:
                old_idx, new_idx = {n:i for i,n in enumerate(old_names)}, {n:i for i,n in enumerate(new_names)}
                if old_names != new_names:
                    add('order', path, old_names, new_names, label, after_path)
                for name in old_names:
                    item_label = (f'容器 {name}' if key in ('containers', 'initContainers') else f'{label + " → " if label else ""}{key} {name}')
                    if name not in new_idx: add('remove', f'{path}/{old_idx[name]}', before=a[old_idx[name]], label=item_label)
                    else: walk(a[old_idx[name]], b[new_idx[name]], f'{path}/{old_idx[name]}', item_label, f'{after_path}/{new_idx[name]}')
                for name in new_names:
                    if name not in old_idx: add('add', f'{after_path}/{new_idx[name]}', after=b[new_idx[name]], label=f'{key} {name}')
                return
            add('modify', path, a, b, label, after_path)
            return
        if type(a) is not type(b) or a != b:
            add('modify', path, a, b, label, after_path)

    walk(old.get('spec'), new.get('spec'), '/spec')
    for key in ('labels', 'annotations'):
        a, b = old.get('metadata', {}), new.get('metadata', {})
        path = '/metadata/' + key
        if key not in a and key in b: add('add', path, after=b[key])
        elif key in a and key not in b: add('remove', path, before=a[key])
        elif key in a and key in b: walk(a[key], b[key], path)
    return result


def prepare(obj, kind, namespace, name, uid, version, text, baseline=None):
    if obj.metadata.uid != uid or obj.metadata.resource_version != version:
        raise RuntimeError('控制器已变化，请重新加载')
    if kind == 'Job' and terminal(obj):
        raise ValueError('已结束的 Job 只读')
    old = baseline if baseline is not None else editable_document(obj, kind)
    new = parse_yaml(text)
    if any(new.get(k) != old.get(k) for k in ('apiVersion', 'kind')):
        raise ValueError('不能修改对象身份或元数据')
    old_meta, new_meta = old.get('metadata', {}), new.get('metadata', {})
    if not isinstance(new_meta, dict) or not same_value({k:v for k,v in old_meta.items() if k not in ('labels','annotations')}, {k:v for k,v in new_meta.items() if k not in ('labels','annotations')}):
        raise ValueError('不能修改对象身份或系统元数据')
    if set(new) != set(old) or not isinstance(new.get('spec'), dict):
        raise ValueError('只能修改 spec、标签及注解')
    ops = changes(old['spec'], new['spec'])
    for key in ('labels','annotations'):
        path = '/metadata/' + key
        if key not in old_meta and key in new_meta: ops.append({'op':'add','path':path,'value':new_meta[key]})
        elif key in old_meta and key not in new_meta: ops.append({'op':'remove','path':path})
        elif key in old_meta: ops += changes(old_meta[key],new_meta[key],path)
    patch = [{'op': 'test', 'path': '/metadata/uid', 'value': uid},
             {'op': 'test', 'path': '/metadata/resourceVersion', 'value': version}] + ops
    return patch, [op['path'] for op in ops]


def patch_controller(kind, namespace, name, patch, dry_run, *, raw=False):
    obj, resource = api(kind)
    return getattr(obj, 'patch_namespaced_' + resource)(name, namespace, patch,
        _preload_content=not raw, dry_run='All' if dry_run else None, field_validation='Strict',
        _content_type='application/json-patch+json', _request_timeout=TIMEOUT)


def controller_row(obj, kind):
    status = obj.status
    conditions = getattr(status, 'conditions', None) or []
    failed = any(c.status == 'True' and c.type in ('ReplicaFailure','Failed') or c.type == 'Progressing' and c.status == 'False' for c in conditions)
    desired = getattr(obj.spec, 'replicas', None)
    ready = getattr(status, 'ready_replicas', None)
    observed = getattr(status, 'observed_generation', None)
    if failed: progress = 'failed'
    elif kind == 'Job': progress = 'completed' if terminal(obj) else 'updating'
    elif kind == 'CronJob': progress = 'submitted'
    elif observed is None or obj.metadata.generation is None or desired is None or (desired and ready is None): progress = 'unknown'
    elif observed >= obj.metadata.generation and (desired or 0) == (ready or 0) and (getattr(status, 'updated_replicas', None) or 0) == (desired or 0): progress = 'completed'
    else: progress = 'updating'
    return {'kind':kind, 'name':obj.metadata.name, 'namespace':obj.metadata.namespace, 'uid':obj.metadata.uid,
            'resource_version':obj.metadata.resource_version, 'created_at':obj.metadata.creation_timestamp,
            'generation':obj.metadata.generation, 'observed_generation':getattr(status, 'observed_generation', None),
            'desired':getattr(obj.spec, 'replicas', None), 'ready':getattr(status, 'ready_replicas', None),
            'succeeded':getattr(status, 'succeeded', None), 'failed':getattr(status, 'failed', None),
            'last_schedule_time':getattr(status, 'last_schedule_time', None),
            'schedule':getattr(obj.spec,'schedule',None), 'time_zone':getattr(obj.spec,'time_zone',None),
            'suspend':getattr(obj.spec,'suspend',None), 'active':len(getattr(status,'active',None) or []) if kind=='CronJob' else None,
            'failed_at':next((c.last_transition_time for c in conditions if c.type=='Failed' and c.status=='True'),None),
            'read_only':kind=='Job', 'terminal':kind == 'Job' and terminal(obj), 'strategy':getattr(getattr(obj.spec, 'update_strategy', None), 'type', None), 'progress':progress}


def inventory(db, keyword='', namespace='', kind='', page=1, page_size=20, *, names=None):
    rows, unavailable, attempted = [], [], 0
    namespaces = [s.strip() for s in settings.workload_platform_namespaces.split(',') if s.strip()]
    for ns in namespaces:
        if namespace and (namespace!=ns if names else namespace.lower() not in ns.lower()): continue
        if db.scalar(select(User.id).where(User.namespace_name == ns).limit(1)) is not None: continue
        parents = None
        for resource_kind in KINDS:
            if kind and kind != resource_kind: continue
            attempted += 1
            try:
                provider, resource = api(resource_kind)
                method = getattr(provider, 'list_namespaced_' + resource)
                objects = _all(lambda **kw: method(ns, **kw))
                if resource_kind == 'CronJob': parents = {o.metadata.name:o.metadata.uid for o in objects}
                if resource_kind == 'Job' and parents is None:
                    cron_api, _ = api('CronJob')
                    parents = {o.metadata.name:o.metadata.uid for o in _all(lambda **kw: cron_api.list_namespaced_cron_job(ns, **kw))}
                for obj in objects:
                    if (not names or obj.metadata.name in names) and keyword.lower() in obj.metadata.name.lower() and permitted(db, resource_kind, ns, obj.metadata.name, obj=obj, parents=parents, namespace_checked=True):
                        rows.append(controller_row(obj, resource_kind))
            except Exception: unavailable.append(f'{ns}/{resource_kind}')
    if attempted and len(unavailable) == attempted:
        raise ConnectionError('控制器数据暂不可用，请检查 Kubernetes 连接及权限')
    rows.sort(key=lambda x:(x['namespace'], x['kind'], x['name']))
    return {'items':rows[(page-1)*page_size:page*page_size], 'total':len(rows), 'unavailable':unavailable,
            'collected_at':datetime.now(timezone.utc)}


def related_pods(obj, kind):
    from app.services.workload_monitor import _controller, make_instance_clients
    ns = obj.metadata.namespace
    if not obj.metadata.uid:
        raise ValueError('missing uid')
    core, apps = make_instance_clients()
    parents = {(kind, obj.metadata.name, obj.metadata.uid)}

    def belongs(item):
        ref = _controller(item.metadata)
        return bool(item.metadata.namespace == ns and ref and ref.uid and
                    (ref.kind, ref.name, ref.uid) in parents)

    if kind in ('Deployment', 'CronJob'):
        child, method = (('ReplicaSet', apps.list_namespaced_replica_set) if kind == 'Deployment'
                         else ('Job', client.BatchV1Api().list_namespaced_job))
        children = _all(lambda **kw: method(ns, **kw))
        parents = {(child, c.metadata.name, c.metadata.uid) for c in children if belongs(c)}
    return [p for p in _all(lambda **kw: core.list_namespaced_pod(ns, **kw)) if belongs(p)]
