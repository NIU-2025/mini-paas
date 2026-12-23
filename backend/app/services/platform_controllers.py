"""Allowlisted platform controller access and optimistic, minimal JSON patches."""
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
        batch = client.BatchV1Api()
        job = batch.read_namespaced_job(name, namespace, _request_timeout=TIMEOUT)
        ref = next((r for r in (job.metadata.owner_references or []) if r.controller and r.kind == 'CronJob'), None)
        if not ref or ('CronJob', ref.name) not in allowed: return False
        parent = batch.read_namespaced_cron_job(ref.name, namespace, _request_timeout=TIMEOUT)
        return bool(ref.uid and ref.uid == parent.metadata.uid)
    except Exception: return False


def api(kind):
    _, cls, resource = KINDS[kind]
    obj = cls()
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
        documents = list(yaml.safe_load_all(value))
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


def changes(old, new, path='/spec'):
    if isinstance(old, dict) and isinstance(new, dict):
        result = []
        escape = lambda x: x.replace('~', '~0').replace('/', '~1')
        for key in sorted(old.keys() - new.keys()): result.append({'op': 'remove', 'path': path + '/' + escape(key)})
        for key in sorted(new.keys() - old.keys()): result.append({'op': 'add', 'path': path + '/' + escape(key), 'value': new[key]})
        for key in sorted(old.keys() & new.keys()): result += changes(old[key], new[key], path + '/' + escape(key))
        return result
    return [] if old == new else [{'op': 'replace', 'path': path, 'value': new}]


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
    if not isinstance(new_meta, dict) or {k:v for k,v in old_meta.items() if k not in ('labels','annotations')} != {k:v for k,v in new_meta.items() if k not in ('labels','annotations')}:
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


def patch_controller(kind, namespace, name, patch, dry_run):
    obj, resource = api(kind)
    return getattr(obj, 'patch_namespaced_' + resource)(name, namespace, patch,
        dry_run='All' if dry_run else None, field_validation='Strict',
        _content_type='application/json-patch+json', _request_timeout=TIMEOUT)
