"""Admin-only workload reads and cross-user instance lifecycle operations."""
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from kubernetes import client
from kubernetes.client.exceptions import ApiException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth_dependencies import require_admin
from app.db.dependencies import get_db
from app.models import Instance, User, Role, user_roles
from app.models.agent import OperationAudit
from app.services.instance_application_service import _set_lifecycle, delete_instance_intent
from app.services.instance_lifecycle import read_optional, verify_ownership, instance_pods, OwnershipError
from app.services.instance_service import make_instance_clients
from app.services.monitoring import kubernetes_provider as kube, prometheus_provider as prom, promql_catalog
from app.services.monitoring.metrics_server_provider import get_metrics, metric_maps
from app.services.monitoring_service import cpu_millicores, memory_bytes
from app.services.ui_audit import audit_ui_operation
from app.services import workload_monitor as workloads
from app.api.platform_management import audit, finish
from app.services import workload_storage as storage

router = APIRouter(prefix='/admin/workload-monitor', tags=['admin-workloads'])
Name = Annotated[str, Path(max_length=253, pattern=r'^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$')]
UID = Annotated[str, Query(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9-]+$')]


def _snapshot(db, user):
    try:
        return workloads.snapshot(db, user)
    except Exception:
        raise HTTPException(status_code=503, detail='工作负载快照暂不可用，请检查 Kubernetes 连接及读取权限') from None


def _visible(db, user, namespace, name, uid):
    try:
        return workloads.visible_pod(db, user, namespace, name, uid)
    except PermissionError:
        raise HTTPException(status_code=403, detail='无权限') from None
    except LookupError:
        raise HTTPException(status_code=404, detail='Pod 不存在或状态已变化') from None
    except ApiException as error:
        raise HTTPException(status_code=404 if error.status == 404 else 503, detail='Pod 不存在或暂不可用') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Pod 数据暂不可用') from None


@router.get('/pods')
def list_pods(category: Literal['all', 'abnormal', 'cluster', 'platform', 'instances', 'other'] = 'all',
              status: Literal['all', 'normal', 'starting', 'abnormal', 'completed', 'terminating', 'unknown'] = 'all',
              namespace: str = Query('', max_length=253), node: str = Query('', max_length=253),
              keyword: str = Query('', max_length=128), owner: str = Query('', max_length=128),
              instance: str = Query('', max_length=128), no_pod: bool = False,
              page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
              snapshot_id: str | None = Query(None, max_length=36, pattern=r'^[a-f0-9-]+$'),
              user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        rows, missing, metrics_available, snapshot_id, collected_at, _fresh = workloads.page_snapshot(db, user, snapshot_id)
    except PermissionError:
        raise HTTPException(status_code=403, detail='无权限') from None
    except Exception:
        raise HTTPException(status_code=503, detail='工作负载快照暂不可用，请检查 Kubernetes 连接及读取权限') from None
    match = lambda value, pattern: not pattern or pattern.lower() in str(value or '').lower()
    base = [r for r in rows if match(r['namespace'], namespace) and match(r['node_name'], node)
            and match(r['name'], keyword) and match(r['owner_name'], owner) and match(r['instance_name'], instance)]
    counts = {key: sum(r['state'] == key for r in base) for key in ('normal', 'starting', 'abnormal', 'completed', 'terminating', 'unknown')}
    counts['total'] = len(base)
    missing = [r for r in missing if match(r['namespace'], namespace) and match(r['owner_name'], owner)
               and match(r['name'], instance or keyword)] if not node else []
    if no_pod:
        selected = missing if category == 'instances' and status == 'all' else []
    else:
        selected = [r for r in base if (category == 'all' or (category == 'abnormal' and r['state'] == 'abnormal')
                    or r['category'] == category) and (status == 'all' or r['state'] == status)]
    selected.sort(key=lambda r: (str(r.get('namespace') or ''), str(r.get('name') or ''), str(r.get('uid') or r.get('id') or '')))
    requested_page = page
    page = min(page, max(1, (len(selected) + page_size - 1) // page_size))
    return {'items': selected[(page-1)*page_size:page*page_size], 'total': len(selected), 'page': page,
            'counts': counts, 'no_pod_count': len(missing), 'metrics_available': metrics_available,
            'collected_at': collected_at, 'snapshot_id': snapshot_id, 'snapshot_reset': False,
            'page_adjusted': page != requested_page}


def _container_details(pod):
    groups = [('container', pod.spec.containers or [], pod.status.container_statuses or []),
              ('init', pod.spec.init_containers or [], pod.status.init_container_statuses or [])]
    result = []
    for kind, specs, statuses in groups:
        by_name = {status.name: status for status in statuses}
        for spec in specs:
            status = by_name.get(spec.name)
            state = status.state if status else None
            detail = (state.waiting or state.terminated) if state else None
            previous = status.last_state if status else None
            resources = spec.resources
            requests = resources.requests or {} if resources else {}
            limits = resources.limits or {} if resources else {}
            def convert(value, converter):
                try:
                    return converter(value)
                except (ValueError, TypeError, ArithmeticError):
                    return None
            result.append({'name': spec.name, 'kind': kind, 'ready': status.ready if status else None,
                'state': 'waiting' if state and state.waiting else 'terminated' if state and state.terminated else 'running' if state and state.running else 'unknown',
                'reason': kube.redact(detail.reason, 240) if detail and detail.reason else None,
                'last_reason': kube.redact(previous.terminated.reason, 240) if previous and previous.terminated and previous.terminated.reason else None,
                'restarts': status.restart_count if status else None,
                'cpu_requests_millicores': convert(requests.get('cpu'), cpu_millicores),
                'memory_requests_bytes': convert(requests.get('memory'), memory_bytes),
                'cpu_limits_millicores': convert(limits.get('cpu'), cpu_millicores),
                'memory_limits_bytes': convert(limits.get('memory'), memory_bytes)})
    return result


@router.get('/pods/{namespace}/{name}')
def pod_detail(namespace: Name, name: Name, uid: UID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    row, pod, core = _visible(db, user, namespace, name, uid)
    containers = _container_details(pod)
    metrics, available = get_metrics(client.CustomObjectsApi(), 'pods', namespace)
    metric = metric_maps(metrics).get((namespace, name)) if available else None
    values = {item['name']: item.get('usage', {}) for item in metric.get('containers', [])} if metric else {}
    for item in containers:
        usage = values.get(item['name'], {}) if item['kind'] == 'container' else {}
        for key, target, convert in [('cpu', 'cpu_usage_millicores', cpu_millicores), ('memory', 'memory_usage_bytes', memory_bytes)]:
            try: item[target] = convert(usage.get(key))
            except (ValueError, TypeError, ArithmeticError): item[target] = None
    try:
        volumes = storage.pod_claims(core, pod)
        storage_error = False
    except Exception:
        volumes = []
        storage_error = True
    try: workloads.ensure_same_pod(core, pod)
    except Exception: raise HTTPException(status_code=409, detail='Pod 已变化，请刷新') from None
    return {**row, 'containers': containers, 'volumes':volumes, 'storage_error':storage_error,
            'storage_cache_seconds':storage.settings.workload_storage_cache_seconds, 'metrics_source': 'metrics-server',
            'metrics_collected_at': metric.get('timestamp') if metric else None,
            'metrics_available': bool(available and metric)}


@router.get('/pods/{namespace}/{name}/storage')
def pod_storage(namespace: Name, name: Name, uid: UID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    _, pod, core = _visible(db, user, namespace, name, uid)
    try:
        claims = storage.pod_claims(core, pod)
        workloads.ensure_same_pod(core, pod)
        return {'items':claims, 'source':'kubernetes'}
    except Exception: raise HTTPException(503, '存储信息暂不可用') from None


@router.delete('/pods/{namespace}/{name}')
def delete_platform_pod(namespace: Name, name: Name, uid: UID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    entry = audit(db,user,'delete','Pod',namespace,name,uid)
    try:
        row, pod, core = _visible(db, user, namespace, name, uid)
        if row['category'] != 'platform' or row['state'] != 'abnormal':
            raise HTTPException(409, '仅可删除当前异常的平台服务 Pod，请刷新')
        current = kube.read_pod(core, namespace, name)
        if (current.metadata.uid != uid or current.metadata.resource_version != pod.metadata.resource_version or
            workloads.classify_status(current)[0] != 'abnormal' or
            workloads._controller(current.metadata) != workloads._controller(pod.metadata)):
            raise HTTPException(409, 'Pod 状态或归属已变化，请刷新')
    except HTTPException as exc:
        finish(db,entry,'blocked' if exc.status_code < 500 else 'failed','HTTP_'+str(exc.status_code)); raise
    except Exception:
        finish(db,entry,'failed','VERIFY_ERROR'); raise HTTPException(503, '无法核验 Pod 状态') from None
    entry.request_payload = {**entry.request_payload, 'resource_version':pod.metadata.resource_version,
                             'controller':row.get('controller')}
    from app.services.operation_service import payload_hash
    entry.payload_hash = payload_hash(entry.request_payload)
    try:
        core.delete_namespaced_pod(name, namespace, body=client.V1DeleteOptions(
            preconditions=client.V1Preconditions(uid=uid,resource_version=pod.metadata.resource_version)), _request_timeout=8)
        finish(db,entry,'succeeded')
        result = 'accepted'
        try:
            after = kube.read_pod(core,namespace,name)
            if after.metadata.uid != uid: result = 'deleted'
        except ApiException as exc:
            if exc.status == 404: result = 'deleted'
        except Exception: pass
        return {'status':result, 'operation_id':entry.operation_id}
    except ApiException as exc:
        finish(db,entry,'unknown' if not exc.status or exc.status >= 500 else 'failed','KUBERNETES_'+str(exc.status))
        raise HTTPException(409 if exc.status in (404,409) else 403 if exc.status == 403 else 503,
                            'Pod 已变化或删除结果未知，请刷新确认') from None
    except Exception:
        finish(db,entry,'unknown','CONNECTION_ERROR')
        raise HTTPException(503,'删除结果未知，请刷新确认，勿自动重试') from None


@router.get('/pods/{namespace}/{name}/events')
def pod_events(namespace: Name, name: Name, uid: UID, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    _, pod, core = _visible(db, user, namespace, name, uid)
    try:
        data = kube.events(core, pod)
        workloads.ensure_same_pod(core, pod)
        return {'data': data, 'source': 'kubernetes', 'collected_at': datetime.now(timezone.utc)}
    except Exception:
        raise HTTPException(status_code=503, detail='事件暂不可用或 Pod 已变化') from None


@router.get('/pods/{namespace}/{name}/logs')
def pod_logs(namespace: Name, name: Name, uid: UID,
             container: str = Query(..., min_length=1, max_length=63, pattern=r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$'),
             tail_lines: int = Query(100, ge=1, le=500), user: User = Depends(require_admin), db: Session = Depends(get_db)):
    _, pod, core = _visible(db, user, namespace, name, uid)
    try:
        data = kube.logs(core, pod, container, tail_lines)
        workloads.ensure_same_pod(core, pod)
        return {'data': data, 'source': 'kubernetes', 'collected_at': datetime.now(timezone.utc)}
    except ValueError:
        raise HTTPException(status_code=422, detail='容器或日志行数无效') from None
    except Exception:
        raise HTTPException(status_code=503, detail='日志暂不可用或 Pod 已变化') from None


@router.get('/pods/{namespace}/{name}/metrics')
def pod_metrics(namespace: Name, name: Name, uid: UID, range: Literal['1h', '6h', '24h'] = '1h',
                user: User = Depends(require_admin), db: Session = Depends(get_db)):
    _, pod, core = _visible(db, user, namespace, name, uid)
    try:
        result = prom.history(promql_catalog.admin_pod_queries(namespace, name), range,
                              {'type': 'pod', 'name': name, 'namespace': namespace, 'uid': uid})
    except Exception:
        raise HTTPException(status_code=503, detail='历史指标暂不可用') from None
    try: workloads.ensure_same_pod(core, pod)
    except Exception: raise HTTPException(status_code=409, detail='Pod 已变化，请刷新') from None
    return result


class TargetVersion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    updated_at: str = Field(min_length=1, max_length=64)
    pod_uid: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[A-Za-z0-9-]+$')


class DeleteTarget(TargetVersion):
    confirmation_name: str = Field(min_length=1, max_length=40)


def _locked_roles(db, user_id):
    return set(db.scalars(select(Role.role_code).join(user_roles, user_roles.c.role_id == Role.id)
                          .where(user_roles.c.user_id == user_id).with_for_update()).all())


def reject_target_override(request: Request):
    if {'namespace', 'namespace_name', 'owner', 'owner_id', 'owner_user_id', 'user_id'}.intersection(request.query_params):
        raise HTTPException(status_code=422, detail='不允许指定目标用户或工作空间')


def _target(db, actor, instance_id, body):
    # Lock the user row used by role changes before acquiring the instance lock.
    current_actor = db.get(User, actor.id, with_for_update=True, populate_existing=True)
    if current_actor is None or current_actor.status != 'active':
        raise HTTPException(status_code=403, detail='无权限')
    if 'admin' not in _locked_roles(db, current_actor.id):
        raise HTTPException(status_code=403, detail='无权限')
    owner_id = db.scalar(select(Instance.user_id).where(Instance.id == instance_id))
    if owner_id is None or owner_id == actor.id:
        raise HTTPException(status_code=404, detail='目标实例不可用')
    owner = db.get(User, owner_id, with_for_update=True, populate_existing=True)
    if owner is None:
        raise HTTPException(status_code=404, detail='目标实例不可用')
    if _locked_roles(db, owner.id) != {'user'}:
        raise HTTPException(status_code=404, detail='目标实例不可用')
    instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == owner.id)
                          .with_for_update().execution_options(populate_existing=True)).first()
    if instance is None:
        raise HTTPException(status_code=404, detail='目标实例不可用')
    db.info['ui_target'] = {'id': owner.id, 'name': owner.username, 'namespace': owner.namespace_name, 'resource_name': instance.name}
    if instance.updated_at is None or instance.updated_at.isoformat() != body.updated_at:
        raise HTTPException(status_code=409, detail='实例状态已变化，请刷新后重试')
    if isinstance(body, DeleteTarget) and body.confirmation_name != instance.name:
        raise HTTPException(status_code=422, detail='确认名称与实例名称不一致')
    if isinstance(body, DeleteTarget) and instance.operation_status != 'idle' and not (
        instance.cleanup_action == 'user_delete' and instance.operation_status in ('deleting', 'cleanup_pending')
    ):
        raise HTTPException(status_code=409, detail='实例正在执行其他操作')
    if body.pod_uid:
        try:
            core, _ = make_instance_clients()
            matching = [pod for pod in instance_pods(core, owner, instance) if pod.metadata.uid == body.pod_uid]
            if len(matching) != 1:
                raise HTTPException(status_code=409, detail='Pod 已变化，请刷新后重试')
            verify_ownership(matching[0], owner, instance)
        except HTTPException:
            raise
        except OwnershipError:
            raise HTTPException(status_code=409, detail='Pod 归属异常') from None
        except Exception:
            raise HTTPException(status_code=503, detail='无法验证 Pod，请稍后重试') from None
    if isinstance(body, DeleteTarget):
        try:
            core, apps = make_instance_clients()
            resources = [read_optional(apps.read_namespaced_deployment, instance.deployment_name, owner.namespace_name),
                         read_optional(core.read_namespaced_persistent_volume_claim, instance.pvc_name, owner.namespace_name)]
            resources.extend(instance_pods(core, owner, instance))
            for resource in resources:
                if resource is not None:
                    verify_ownership(resource, owner, instance)
        except OwnershipError:
            raise HTTPException(status_code=409, detail='实例资源归属异常，不能删除') from None
        except Exception:
            raise HTTPException(status_code=503, detail='无法验证实例资源归属，请稍后重试') from None
    return owner, current_actor


def _operate(instance_id, action, body, user, db):
    owner, actor = _target(db, user, instance_id, body)
    result = (delete_instance_intent(instance_id, owner, db, actor=actor) if action == 'delete' else
              _set_lifecycle(instance_id, action, owner, db, actor=actor))
    return {**result, 'operation_id': db.info['ui_operation_id'], 'status': 'accepted'}


@router.post('/instances/{instance_id}/stop', status_code=202)
@audit_ui_operation('stop', cross_user=True)
def stop(instance_id: int, body: TargetVersion, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    reject_target_override(request)
    return _operate(instance_id, 'stop', body, user, db)


@router.post('/instances/{instance_id}/restart', status_code=202)
@audit_ui_operation('restart', cross_user=True)
def restart(instance_id: int, body: TargetVersion, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    reject_target_override(request)
    return _operate(instance_id, 'restart', body, user, db)


@router.delete('/instances/{instance_id}', status_code=202)
@audit_ui_operation('delete', cross_user=True)
def delete(instance_id: int, body: DeleteTarget, request: Request, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    reject_target_override(request)
    return _operate(instance_id, 'delete', body, user, db)


@router.get('/operations/{operation_id}')
def operation_status(operation_id: str, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    actor = db.get(User, user.id, with_for_update=True, populate_existing=True)
    if not actor or actor.status != 'active' or 'admin' not in _locked_roles(db, user.id):
        raise HTTPException(status_code=403, detail='无权限')
    audit = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.actor_user_id == user.id, OperationAudit.source == 'ui')).first()
    if not audit or not audit.target_user_id or audit.target_user_id == user.id:
        raise HTTPException(status_code=404, detail='操作不存在')
    owner = db.get(User, audit.target_user_id, with_for_update=True, populate_existing=True)
    if not owner or _locked_roles(db, owner.id) != {'user'}:
        raise HTTPException(status_code=404, detail='操作不存在')
    return {'operation_id': audit.operation_id, 'status': audit.execution_status, 'error_code': audit.error_code,
            'result_summary': audit.result_summary, 'updated_at': audit.updated_at}
