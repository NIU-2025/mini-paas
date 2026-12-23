from datetime import timezone
from types import SimpleNamespace
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select, update
from app.models import Instance
from app.models.agent import AgentToolExecution, OperationAudit
from app.core.config import settings
from app.services.resource_quota_service import reserve_instance_resources
from app.services.instance_service import CreationError, create_resources, make_instance_clients
from app.services.instance_lifecycle import (instance_pods, verify_ownership, scale_instance, restart_instance,
    OwnershipError, WorkloadNotFound, read_optional)
from app.services.instance_reconciler import utcnow, pod_ready
from app.services.operation_service import record_ui_intent, bind_approved_intent, OperationConflict



def _mark_tool_accepted(db, operation):
    if operation is not None and not getattr(operation, 'plan_item_id', None):
        db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == operation.operation_id)
                   .values(execution_status='succeeded', result_summary='操作请求已受理', finished_at=utcnow()))



def _mark_result_unknown(db, instance, code):
    operation_id = getattr(instance, 'active_operation_id', None)
    if operation_id:
        db.execute(update(OperationAudit).where(OperationAudit.operation_id == operation_id,
            OperationAudit.resource_id == instance.id,
            OperationAudit.execution_status.in_(['accepted', 'executing', 'unknown']))
            .values(execution_status='unknown', error_code=code, result_summary='外部操作结果待协调'))


def _mark_result_failed(db, instance, code):
    operation_id = getattr(instance, 'active_operation_id', None)
    if operation_id:
        now = utcnow()
        db.execute(update(OperationAudit).where(OperationAudit.operation_id == operation_id,
            OperationAudit.resource_id == instance.id,
            OperationAudit.execution_status.in_(['accepted', 'executing', 'unknown']))
            .values(execution_status='failed', error_code=code, result_summary='实例创建失败，资源清理中', finished_at=now))
        db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == operation_id)
            .values(execution_status='failed', error_code=code, result_summary='实例创建失败，资源清理中', finished_at=now))


def create_instance_intent(db, user, body, quota, image, operation=None):
    """Commit the resource reservation and the unique business intent together.

    Callers hold the quota row lock and, for Agent calls, the approval/run locks.
    No Kubernetes writes happen before this transaction has committed.
    """
    # Locking reads see current committed rows even under MySQL REPEATABLE READ.
    existing = db.scalars(select(Instance.id).where(Instance.user_id == user.id)
                          .with_for_update()).all()
    if len(existing) >= min(settings.user_namespace_quota_pods, settings.user_namespace_quota_pvcs):
        raise HTTPException(status_code=409, detail='实例数量已达工作空间上限')
    if db.scalar(select(Instance.id).where(Instance.user_id == user.id, Instance.name == body.name)
                 .with_for_update()) is not None:
        raise HTTPException(status_code=409, detail='实例名称已存在')
    image_snapshot = SimpleNamespace(image_pull_policy=image.image_pull_policy,
        startup_command=image.startup_command, startup_args=image.startup_args)
    temporary = uuid4().hex
    instance = Instance(user_id=user.id, image_id=image.id, name=body.name, image_ref=image.image_ref,
        cpu_millicores=body.cpu_millicores, memory_mib=body.memory_mib, storage_gib=body.storage_gib,
        deployment_name=f'tmp-{temporary}', pvc_name=f'tmp-{temporary}-pvc', creation_status='provisioning',
        desired_state='running', operation_status='idle', provisioning_started_at=utcnow(),
        ssh_enabled=body.ssh_enabled, ssh_capable_snapshot=bool(image.ssh_supported))
    db.add(instance)
    db.flush()
    instance.deployment_name = f'mp-{instance.id}'
    instance.pvc_name = f'mp-{instance.id}-workspace'
    reserve_instance_resources(db, quota, instance, body.cpu_millicores, body.memory_mib, body.storage_gib)
    if operation is None:
        record_ui_intent(db, user, instance, 'create', body.model_dump())
    else:
        bind_approved_intent(operation, user, instance, 'create')
        _mark_tool_accepted(db, operation)
    db.commit()
    return instance.id, image_snapshot


def provision_created_instance(db, user, instance_id, image_snapshot, core, apps, *, create_fn=None):
    """Submit the committed intent once; uncertain results are reconciled, never replayed here."""
    instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user.id)
                          .with_for_update().execution_options(populate_existing=True)).first()
    if instance is None or instance.creation_status != 'provisioning' or instance.operation_status != 'idle':
        db.rollback()
        raise HTTPException(status_code=409, detail='实例状态已变化，请刷新')
    try:
        (create_fn or create_resources)(user, instance, image_snapshot, core, apps)
    except CreationError as error:
        instance.failure_code = error.code
        if error.code == 'kubernetes_unavailable':
            _mark_result_unknown(db, instance, 'KUBERNETES_UNAVAILABLE')
        else:
            instance.creation_status = 'failed'
            instance.operation_status = 'cleanup_pending'
            instance.cleanup_action = 'creation_failure'
            _mark_result_failed(db, instance, error.code)
        db.commit()
        message = '资源额度不足' if error.code == 'quota_exceeded' else ('资源名称冲突' if error.status == 409 else 'Kubernetes API 暂不可用')
        raise HTTPException(status_code=error.status, detail=message) from None
    except Exception:
        instance.failure_code = 'provisioning_error'
        _mark_result_unknown(db, instance, 'EXTERNAL_RESULT_UNKNOWN')
        db.commit()
        raise HTTPException(status_code=503, detail='实例创建暂不可用') from None
    db.commit()
    return instance


def _owned_locked(db, instance_id, user):
    instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user.id)
                          .with_for_update().execution_options(populate_existing=True)).first()
    if instance is None:
        raise HTTPException(status_code=404, detail='实例不存在')
    return instance


def _check_approved_target(instance, operation):
    if operation is None:
        return
    payload = operation.request_payload if isinstance(operation.request_payload, dict) else {}
    expected = payload.get('instance_state')
    actual = {'id': instance.id, 'creation_status': instance.creation_status,
              'desired_state': instance.desired_state, 'operation_status': instance.operation_status}
    if expected != actual:
        raise HTTPException(status_code=409, detail='实例状态已变化，请重新发起')


def inspect_lifecycle(instance, action, user):
    try:
        core, apps = make_instance_clients()
        deployment = read_optional(apps.read_namespaced_deployment, instance.deployment_name, user.namespace_name)
        if deployment is None:
            raise WorkloadNotFound()
        verify_ownership(deployment, user, instance)
        if action == 'restart' and not any(pod_ready(p) for p in instance_pods(core, user, instance)):
            raise HTTPException(status_code=409, detail='实例尚未就绪，不能重启')
    except HTTPException:
        raise
    except (WorkloadNotFound, OwnershipError):
        raise HTTPException(status_code=409, detail='实例工作负载不存在或归属异常') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Kubernetes API 暂不可用') from None
    return apps, deployment.spec.replicas


def _set_lifecycle(instance_id, action, user, db, operation=None, *, inspected=None, actor=None):
    instance = _owned_locked(db, instance_id, user)
    _check_approved_target(instance, operation)
    if instance.creation_status != 'created':
        raise HTTPException(status_code=409, detail='实例尚未完成创建')
    target = 'running' if action == 'start' else 'stopped'
    pending = 'starting' if action == 'start' else 'stopping'
    if operation is None and action in ('start', 'stop') and instance.operation_status == pending and instance.desired_state == target:
        if isinstance(getattr(db, 'info', None), dict):
            db.info['ui_noop_status'] = 'accepted'
            db.info['ui_related_operation_id'] = getattr(instance, 'active_operation_id', None)
        return {'message': '请求已受理'}
    if instance.operation_status != 'idle':
        raise HTTPException(status_code=409, detail='实例正在执行其他操作')
    if action == 'restart' and instance.desired_state != 'running':
        raise HTTPException(status_code=409, detail='已停止的实例不能重启')
    apps, replicas = inspected or inspect_lifecycle(instance, action, user)
    if operation is None and action in ('start', 'stop') and instance.desired_state == target and replicas == (1 if action == 'start' else 0):
        return {'message': '请求已受理'}
    instance.desired_state = instance.desired_state if action == 'restart' else target
    instance.operation_status = 'restarting' if action == 'restart' else pending
    # MySQL DATETIME stores whole seconds; use the same value in the rollout annotation.
    instance.operation_started_at = utcnow().replace(microsecond=0)
    instance.operation_error_code = None
    timestamp = instance.operation_started_at.replace(tzinfo=timezone.utc).isoformat()
    try:
        if operation is None:
            record_ui_intent(db, user, instance, action, {'instance_id': instance.id}, **({'actor': actor} if actor else {}))
        else:
            bind_approved_intent(operation, user, instance, action)
            _mark_tool_accepted(db, operation)
    except OperationConflict:
        db.rollback()
        raise HTTPException(status_code=409, detail='实例正在执行其他操作') from None
    db.commit()
    try:
        if action == 'restart':
            restart_instance(user, instance, apps, timestamp)
        else:
            scale_instance(user, instance, apps, 1 if action == 'start' else 0)
    except Exception:
        # Keep the committed intent: a timeout can mean the API accepted the patch.
        _mark_result_unknown(db, instance, 'EXTERNAL_RESULT_UNKNOWN')
        db.commit()
        raise HTTPException(status_code=503, detail='操作结果待确认，系统将继续协调') from None
    return {'message': '请求已受理'}


def delete_instance_intent(instance_id, user, db, operation=None, *, actor=None):
    instance = _owned_locked(db, instance_id, user)
    _check_approved_target(instance, operation)
    if operation is None and instance.cleanup_action == 'user_delete' and instance.operation_status in ('deleting', 'cleanup_pending'):
        if isinstance(getattr(db, 'info', None), dict):
            db.info['ui_noop_status'] = 'accepted'
            db.info['ui_related_operation_id'] = getattr(instance, 'active_operation_id', None)
        return {'message': '删除请求已受理'}
    if operation is not None and (instance.operation_status != 'idle' or instance.active_operation_id):
        raise HTTPException(status_code=409, detail='实例正在执行其他操作')
    instance.operation_status = 'deleting'
    instance.desired_state = 'stopped'
    instance.cleanup_action = 'user_delete'
    instance.operation_started_at = utcnow()
    instance.operation_error_code = None
    try:
        if operation is None:
            record_ui_intent(db, user, instance, 'delete', {'instance_id': instance_id}, **({'actor': actor} if actor else {}))
        else:
            bind_approved_intent(operation, user, instance, 'delete')
            _mark_tool_accepted(db, operation)
    except OperationConflict:
        db.rollback()
        raise HTTPException(status_code=409, detail='实例正在执行其他操作') from None
    db.commit()
    return {'message': '删除请求已受理'}


