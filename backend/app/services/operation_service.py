"""Durable operation snapshots and approval transitions.

Callers hold the conversation and run locks before locking an operation.
This module never executes an instance operation or treats a checkpoint as approval.
"""
import hashlib
import json
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, or_, and_, update
from app.schemas.platform_action import ACTIONS
from app.models.agent import AgentToolExecution

from app.agent.runs import utcnow
from app.models.agent import AgentConversation, AgentRun, OperationAudit, AgentOperationPlan, AgentOperationPlanItem


class OperationConflict(Exception):
    pass


class OperationNotFound(Exception):
    pass


def operation_info(operation):
    payload = operation.request_payload if isinstance(operation.request_payload, dict) else {}
    arguments = payload.get('arguments', payload)
    preview = {key: arguments[key] for key in ('instance_id', 'name', 'image_id', 'cpu_millicores',
        'memory_mib', 'storage_gib', 'ssh_enabled') if isinstance(arguments, dict) and key in arguments}
    if getattr(operation, 'action_type', None) == 'image_build' and isinstance(payload.get('build_preview'), dict):
        preview['build'] = payload['build_preview']
    image = payload.get('image_preview')
    if isinstance(image, dict):
        preview['image'] = {key: image[key] for key in ('image_id', 'image_ref', 'display_name', 'ssh_supported') if key in image}
    platform = operation.action_type in ACTIONS and operation.source == 'agent'
    if platform:
        preview = {}
    safe = platform and payload_hash(payload) == operation.payload_hash
    raw_fields = payload.get('changed_fields')
    changed_fields = ([item[:300] for item in raw_fields[:100] if isinstance(item, str)]
                      if isinstance(raw_fields, list) else None)
    raw_kind = payload.get('kind')
    target_kind = raw_kind if isinstance(raw_kind, str) and len(raw_kind) <= 32 else None
    return {'platform_preview': payload.get('platform_preview') if safe else None,
            'platform_status': {k:v for k,v in (operation.after_state or {}).items()
                if k in ('request','actual','deadline','expected_generation','checked_at','evidence')} if safe else None,
            'target_user_id': getattr(operation, 'target_user_id', None),
            'target_name': getattr(operation, 'target_name_snapshot', None),
            'actor_role': getattr(operation, 'actor_role_snapshot', None),
            'approved_at': getattr(operation, 'approved_at', None),
            'decision_at': getattr(operation, 'decision_at', None),
            'started_at': getattr(operation, 'started_at', None),
            'intent_committed_at': getattr(operation, 'intent_committed_at', None),
            'finished_at': getattr(operation, 'finished_at', None),
            'operation_id': operation.operation_id, 'run_id': operation.run_id, 'source': operation.source,
            'plan_item_id': getattr(operation, 'plan_item_id', None),
            'action_type': operation.action_type, 'resource_type': operation.resource_type,
            'resource_id': operation.resource_id, 'resource_name': operation.resource_name,
            'target_kind': target_kind, 'changed_fields': changed_fields,
            'namespace': operation.namespace_snapshot, 'approval_status': operation.approval_status,
            'execution_status': operation.execution_status, 'expires_at': operation.expires_at,
            'result_summary': operation.result_summary, 'error_code': operation.error_code,
            'created_at': operation.created_at, 'updated_at': operation.updated_at, 'preview': preview}


def payload_hash(payload):
    data = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def record_ui_intent(db, user, instance, action, payload, *, actor=None):
    if getattr(instance, 'active_operation_id', None):
        raise OperationConflict('instance has an active operation')
    now = utcnow()
    info = getattr(db, 'info', None)
    request_id = info.get('ui_operation_id') if isinstance(info, dict) else None
    actor = actor or user
    operation = OperationAudit(operation_id=request_id or str(uuid4()), actor_user_id=actor.id, target_user_id=user.id,
        actor_name_snapshot=actor.username, target_name_snapshot=user.username, source='ui', action_type=action,
        actor_role_snapshot='admin' if actor.id != user.id else None,
        resource_type='instance', resource_id=instance.id, resource_name=instance.name,
        namespace_snapshot=user.namespace_name, request_payload=payload, payload_hash=payload_hash(payload),
        approval_status='not_required', execution_status='accepted', intent_committed_at=now, started_at=now)
    instance.active_operation_id = operation.operation_id
    db.add(operation)
    return operation


def bind_approved_intent(operation, user, instance, action):
    """Bind an already locked and revalidated approval to one business intent."""
    payload = operation.request_payload if isinstance(operation.request_payload, dict) else {}
    arguments = payload.get('arguments', {})
    if (operation.approval_status != 'approved' or operation.approved_by_user_id != user.id or
            operation.actor_user_id != user.id or operation.target_user_id != user.id or
            operation.action_type != action or operation.intent_committed_at is not None or
            operation.execution_status != 'pending' or not operation.expires_at or operation.expires_at <= utcnow() or
            payload_hash(operation.request_payload) != operation.payload_hash or instance.user_id != user.id or
            operation.namespace_snapshot != user.namespace_name or not isinstance(arguments, dict) or
            (action != 'create' and arguments.get('instance_id') != instance.id) or
            (action == 'create' and arguments.get('name') != instance.name) or
            getattr(instance, 'active_operation_id', None)):
        raise OperationConflict('operation cannot be executed')
    operation.resource_id = instance.id
    operation.execution_status = 'accepted'
    operation.started_at = utcnow()
    operation.intent_committed_at = operation.started_at
    instance.active_operation_id = operation.operation_id


def prepare_operation(db, *, user, run, tool_call_id, action, payload, resource_name, namespace, ttl_seconds, plan_item_id=None):
    if not tool_call_id or len(tool_call_id) > 64:
        raise ValueError('invalid tool call id')
    platform = action in ACTIONS
    if platform and (plan_item_id or 'admin' not in {r.role_code for r in user.roles} or user.status != 'active'):
        raise OperationConflict('administrator required')
    if not platform and action not in ('create', 'start', 'stop', 'restart', 'delete', 'image_build'):
        raise ValueError('invalid action')
    if run.user_id != user.id or getattr(run, 'cancel_requested_at', None):
        raise OperationConflict('run is not eligible')
    item = None
    if plan_item_id:
        item = db.scalar(select(AgentOperationPlanItem).join(AgentOperationPlan).where(
            AgentOperationPlan.run_id == run.id, AgentOperationPlan.user_id == user.id,
            AgentOperationPlanItem.id == plan_item_id).with_for_update().execution_options(populate_existing=True))
        if (run.graph_version != 'multi-op-v1' or run.status != 'resume_pending' or not item or
                item.status != 'preparing' or item.operation_id or item.id != tool_call_id or
                item.action_type != action or item.resource_name != resource_name or
                item.arguments != payload.get('arguments') or namespace != user.namespace_name or
                db.scalar(select(OperationAudit.id).where(OperationAudit.plan_item_id == item.id))):
            raise OperationConflict('invalid plan item')
    elif (run.status != 'running' or getattr(run, 'graph_version', None) == 'multi-op-v1' or
            db.scalars(select(OperationAudit.id).where(OperationAudit.run_id == run.id)).first() is not None):
        raise OperationConflict('run already has an operation or is not eligible')
    now = utcnow()
    operation = OperationAudit(operation_id=str(uuid4()), run_id=run.id, tool_call_id=tool_call_id,
        actor_user_id=user.id, target_user_id=None if platform else user.id, actor_name_snapshot=user.username,
        target_name_snapshot=None if platform else user.username, source='agent', action_type=action,
        actor_role_snapshot='admin' if platform else None,
        before_state=payload['platform_preview'] if platform else None,
        after_state={'request':'not_started','actual':'not_started'} if platform else None,
        resource_type=('pod' if action == 'platform_pod_delete' else 'controller') if platform else 'image_build' if action == 'image_build' else 'instance',
        resource_name=resource_name, namespace_snapshot=namespace, request_payload=payload,
        payload_hash=payload_hash(payload), approval_status='pending', execution_status='pending',
        expires_at=now + timedelta(seconds=ttl_seconds))
    db.add(operation)
    if item:
        operation.plan_item_id = item.id
        item.operation_id = operation.operation_id
        item.status = 'awaiting_approval'
    else:
        run.status = 'preparing_approval'
    db.flush()
    return operation


def approved_operation_for_execution(db, user_id, operation_id):
    """Lock and recheck the durable authorization; this does not execute it."""
    operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.actor_user_id == user_id, OperationAudit.source == 'agent',
        or_(and_(OperationAudit.action_type.in_(tuple(ACTIONS)), OperationAudit.target_user_id.is_(None)),
            and_(OperationAudit.action_type.not_in(tuple(ACTIONS)), OperationAudit.target_user_id == user_id)))
        .with_for_update().execution_options(populate_existing=True)).first()
    if operation is None:
        raise OperationNotFound()
    if operation.approval_status != 'approved' or operation.approved_by_user_id != user_id:
        raise OperationConflict('operation is not approved')
    if payload_hash(operation.request_payload) != operation.payload_hash:
        raise OperationConflict('operation snapshot changed')
    if operation.intent_committed_at is not None:
        return operation
    if (operation.execution_status != 'pending' or operation.expires_at is None or
            operation.expires_at <= utcnow()):
        raise OperationConflict('operation is expired or unavailable')
    return operation


def decide_operation(db, user_id, operation_id, decision):
    if decision not in ('approved', 'rejected'):
        raise ValueError('invalid decision')
    locator = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.actor_user_id == user_id)).first()
    if locator is None:
        raise OperationNotFound()
    run_id = locator.run_id
    run_locator = db.get(AgentRun, run_id) if run_id else None
    if run_locator is None or run_locator.conversation_id is None:
        raise OperationConflict('run unavailable')
    conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == run_locator.conversation_id,
        AgentConversation.user_id == user_id).with_for_update()).first()
    run = db.scalars(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id)
                     .with_for_update().execution_options(populate_existing=True)).first()
    operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.actor_user_id == user_id).with_for_update().execution_options(populate_existing=True)).first()
    if conversation is None or run is None or operation is None:
        raise OperationNotFound()
    plan_item_id = getattr(operation, 'plan_item_id', None)
    if not plan_item_id and operation.approval_status == decision:
        return operation
    if (operation.approval_status != 'pending' or run.status != 'awaiting_approval' or
            conversation.active_run_id != run.id or operation.expires_at is None or operation.expires_at <= utcnow() or
            payload_hash(operation.request_payload) != operation.payload_hash):
        raise OperationConflict('operation cannot be decided')
    if plan_item_id:
        from app.agent.operation_plans import apply_decision
        apply_decision(db, run, operation, decision)
    operation.approval_status = decision
    operation.approved_by_user_id = user_id
    operation.decision_at = utcnow()
    if decision == 'approved':
        operation.approved_at = operation.decision_at
    if not plan_item_id:
        db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == operation_id)
                   .values(execution_status='pending' if decision == 'approved' else 'rejected'))
        run.status = 'resume_pending'
    return operation
