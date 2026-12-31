"""Administrator-only controller and storage management endpoints."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import uuid4
import yaml
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from kubernetes.client.exceptions import ApiException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from app.api.auth_dependencies import require_admin
from app.db.dependencies import get_db
from app.models import User
from app.models.agent import OperationAudit
from app.services.operation_service import payload_hash
from app.services import platform_controllers as ctl, workload_storage as storage
from app.services.monitoring.log_sanitizer import redact
import json
import hashlib
import hmac
from app.services.workload_monitor import TIMEOUT

router = APIRouter(prefix='/admin/platform', tags=['platform-management'])
Kind = Literal['Deployment', 'StatefulSet', 'CronJob', 'Job']
Name = Annotated[str, Path(min_length=1,max_length=253,pattern=r'^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$')]
UID = Annotated[str, Query(min_length=1,max_length=128,pattern=r'^[A-Za-z0-9-]+$')]


def audit(db, user, action, resource, namespace, name, uid, version=None, paths=None):
    payload = {'uid':uid, 'kind':resource, 'resource_version':version, 'changed_fields':(paths or [])[:100]}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    entry = OperationAudit(operation_id=str(uuid4()), actor_user_id=user.id, actor_name_snapshot=user.username,
        actor_role_snapshot='admin', source='ui', action_type=action, resource_type='controller' if resource != 'Pod' else 'pod',
        resource_name=name[:253], namespace_snapshot=namespace[:128], request_payload=payload, payload_hash=payload_hash(payload),
        approval_status='not_required', execution_status='executing', started_at=now)
    db.add(entry); db.commit(); return entry


def finish(db, entry, status, code=None):
    entry.execution_status = status; entry.error_code = code
    entry.result_summary = {'succeeded':'请求已提交', 'failed':'请求失败', 'blocked':'请求被校验拒绝', 'unknown':'操作结果未知'}[status]
    entry.finished_at = datetime.now(timezone.utc).replace(tzinfo=None); db.commit()


def error(exc):
    from app.services.system_logs import emit_event
    emit_event('platform','controller_validation','failed' if isinstance(exc,ApiException) else 'denied',
               dependency='kubernetes' if isinstance(exc,ApiException) else None,error=exc)
    if isinstance(exc, LookupError): return HTTPException(404, '目标不存在或不在允许范围')
    if isinstance(exc, RuntimeError): return HTTPException(409, str(exc))
    if isinstance(exc, ValueError): return HTTPException(422, str(exc))
    if isinstance(exc, ApiException):
        if exc.status == 422:
            try:
                message = json.loads(exc.body or '{}').get('message', '')
                if 'test failed' in message.lower() or 'test operation' in message.lower():
                    return HTTPException(409,'控制器已变化，请重新加载')
                return HTTPException(422,'Kubernetes 校验失败：' + redact(message, 300))
            except (ValueError, TypeError): pass
        return HTTPException(409 if exc.status == 409 else 403 if exc.status == 403 else 404 if exc.status == 404 else 422 if exc.status == 422 else 503,
                             'Kubernetes 校验失败或资源已变化，请检查配置并刷新')
    return HTTPException(503, '数据暂不可用，请稍后重试')


controller_row = ctl.controller_row
associate_owners = storage.associate_owners


@router.get('/controllers')
def controllers(keyword: str = Query('', max_length=128), namespace: str = Query('', max_length=253),
                kind: str = Query('', max_length=32), page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
                user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        return ctl.inventory(db, keyword, namespace, kind, page, page_size)
    except ConnectionError as exc:
        raise HTTPException(503, str(exc)) from None


@router.get('/controllers/{kind}/{namespace}/{name}')
def controller(kind: Kind, namespace: Name, name: Name, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        obj = ctl.read(db, kind, namespace, name)
        return {**controller_row(obj,kind), 'yaml':yaml.safe_dump(ctl.raw_document(kind,namespace,name,obj), allow_unicode=True, sort_keys=False)}
    except Exception as exc: raise error(exc) from None


class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    uid: str = Field(min_length=1,max_length=128)
    resource_version: str = Field(min_length=1,max_length=128)
    yaml: str = Field(min_length=1,max_length=262144)
    check_token: str | None = Field(default=None, min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$')


def check_token(kind, namespace, name, body):
    key = ctl.settings.jwt_secret_key
    if not key or len(key) < 32:
        raise RuntimeError('检查服务未配置，请联系管理员')
    value = json.dumps([kind, namespace, name, body.uid, body.resource_version, body.yaml],
                       ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hmac.new(key.encode('utf-8'), b'controller-preview-v1\0' + value, hashlib.sha256).hexdigest()


def validate_edit(kind, namespace, name, body, db, *, preview=False):
    obj = ctl.read(db,kind,namespace,name)
    baseline = ctl.raw_document(kind,namespace,name,obj)
    patch, paths = ctl.prepare(obj,kind,namespace,name,body.uid,body.resource_version,body.yaml,baseline)
    if paths: ctl.patch_controller(kind,namespace,name,patch,True)
    if preview:
        parsed = ctl.parse_yaml(body.yaml)
        details = ctl.semantic_changes(baseline, parsed)
        if bool(paths) != bool(details):
            raise ValueError('无法完整确认变更，请重新检查 YAML')
        before_yaml = yaml.safe_dump(baseline, allow_unicode=True, sort_keys=False)
        if len(before_yaml.splitlines()) > 5000 or len(body.yaml.splitlines()) > 5000:
            raise ValueError('YAML 超过 5000 行，无法完整预览，请缩小配置范围')
        return patch, paths, details, before_yaml
    if paths and hasattr(db,'info') and isinstance(db.info,dict):
        from app.services.log_business import controller_changes
        db.info['controller_changes']=controller_changes(baseline,ctl.parse_yaml(body.yaml))
    return patch, paths


@router.post('/controllers/{kind}/{namespace}/{name}/check')
def check_controller(kind: Kind, namespace: Name, name: Name, body: Edit, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        _, paths, details, before_yaml = validate_edit(kind,namespace,name,body,db,preview=True)
        return {'changed_fields':paths, 'valid':True, 'changes':details, 'before_yaml':before_yaml,
                'check_token':check_token(kind, namespace, name, body)}
    except Exception as exc: raise error(exc) from None


@router.put('/controllers/{kind}/{namespace}/{name}')
def save_controller(kind: Kind, namespace: Name, name: Name, body: Edit, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    entry = audit(db,user,'update',kind,namespace,name,body.uid,body.resource_version)
    try:
        if not body.check_token or not hmac.compare_digest(body.check_token, check_token(kind, namespace, name, body)):
            finish(db, entry, 'blocked', 'CHECK_TOKEN_INVALID')
            raise HTTPException(409, '检查结果已失效，请重新检查')
    except RuntimeError as exc:
        finish(db, entry, 'failed', 'CHECK_SERVICE_UNAVAILABLE')
        raise HTTPException(503, str(exc)) from None
    try: patch, paths = validate_edit(kind,namespace,name,body,db)
    except Exception as exc:
        response = error(exc); finish(db,entry,'blocked' if response.status_code < 500 else 'failed','HTTP_'+str(response.status_code))
        raise response from None
    entry.request_payload = {**entry.request_payload, 'changed_fields':paths[:100]}
    entry._log_changes=db.info.pop('controller_changes',[]) if isinstance(getattr(db,'info',None),dict) else []
    entry.payload_hash = payload_hash(entry.request_payload)
    if not paths:
        finish(db,entry,'succeeded')
        return {'status':'unchanged', 'changed_fields':[]}
    try:
        ctl.patch_controller(kind,namespace,name,patch,False)
        finish(db,entry,'succeeded')
        return {'status':'submitted', 'operation_id':entry.operation_id, 'changed_fields':paths}
    except ApiException as exc:
        finish(db,entry,'unknown' if not exc.status or exc.status >= 500 else 'failed', 'KUBERNETES_' + str(exc.status))
        raise error(exc) from None
    except Exception:
        finish(db,entry,'unknown','CONNECTION_ERROR')
        raise HTTPException(503,'提交结果未知，请重新加载确认，切勿自动重试') from None


@router.get('/storage/{kind}')
def storage_list(kind: Literal['pvc','pv'], keyword: str = Query('',max_length=128), namespace: str = Query('',max_length=253),
                 status: str = Query('',max_length=32), storage_class: str = Query('',max_length=128),
                 page: int = Query(1,ge=1), page_size: int = Query(10,ge=1,le=100), user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        _, pvcs, pvs, _ = storage.inventory()
        associate_owners(db,pvcs,pvs)
    except Exception: raise HTTPException(503,'存储资源暂不可用，请检查 Kubernetes 连接和权限') from None
    rows = pvcs if kind == 'pvc' else pvs
    rows = [r for r in rows if keyword.lower() in r['name'].lower() and namespace.lower() in str(r.get('namespace') or '').lower()
            and status.lower() in (r['phase'] or '').lower() and storage_class.lower() in (r['storage_class'] or '').lower()]
    rows.sort(key=lambda r:(r.get('namespace') or '',r['name']))
    return {'items':rows[(page-1)*page_size:page*page_size], 'total':len(rows), 'collected_at':datetime.now(timezone.utc),
            'cache_seconds':storage.settings.workload_storage_cache_seconds}


@router.get('/storage/{kind}/{name}')
def storage_detail(kind: Literal['pvc','pv'], name: Name, uid: UID, namespace: str = Query('',max_length=253),
                   user: User = Depends(require_admin), db: Session = Depends(get_db)):
    try:
        core, claims, volumes, _ = storage.inventory()
        associate_owners(db,claims,volumes)
        row = next((r for r in (claims if kind=='pvc' else volumes) if r['name']==name and r['uid']==uid and (kind=='pv' or r['namespace']==namespace)), None)
        if not row: raise LookupError()
        if kind == 'pvc':
            try:
                from app.services.monitoring.kubernetes_provider import events
                obj = core.read_namespaced_persistent_volume_claim(name,namespace,_request_timeout=TIMEOUT)
                row['events'] = events(core,obj) if obj.metadata.uid == uid else []
            except Exception: row['events'] = None
        else:
            try:
                from app.services.monitoring.kubernetes_provider import event_row
                events = core.list_event_for_all_namespaces(field_selector=f'involvedObject.uid={uid}', _request_timeout=TIMEOUT)
                row['events'] = sorted((event_row(e) for e in events.items if e.involved_object.uid == uid), key=lambda e:str(e['time'] or ''), reverse=True)[:50]
            except Exception: row['events'] = None
        return row
    except Exception as exc: raise error(exc) from None


@router.post('/storage/pvc/{namespace}/{name}/sample')
def sample_storage(namespace: Name, name: Name, uid: UID, user: User = Depends(require_admin)):
    try: return storage.scan(namespace,name,uid)
    except ApiException as exc: raise HTTPException(403 if exc.status == 403 else 503, '无执行权限或存储采集暂不可用') from None
    except Exception as exc: raise error(exc) from None
