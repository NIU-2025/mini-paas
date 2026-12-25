"""Durable, server-owned preparation of agent operations."""
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.agent.runs import utcnow
from app.agent.tools import audit
from app.schemas.platform_action import ACTIONS, WRITES
from app.services import platform_operations as platform
from app.agent.tools.platform import build_registry
from app.agent.tools.authorization import allowed_for_user
from app.core.config import settings
from app.services.personal_model_config import ModelConfigError
from app.db.session import SessionLocal
from app.models import User, ContainerImage, Role, Instance
from app.models.user import user_roles
from app.models.agent import AgentConversation, AgentRun, AgentToolExecution, OperationAudit
from app.services import image_build_service as builds
from app.services.image_build_registry import BuildError
from app.services.operation_preflight import check_operation, PreflightError
from app.services.operation_service import prepare_operation, approved_operation_for_execution, payload_hash, OperationConflict, OperationNotFound
from app.services.resource_quota_service import QuotaError, check_synced, lock_user_quota


def _current_authorized(db, user, tool):
    # Locking reads bypass an earlier REPEATABLE READ snapshot and prevent a
    # concurrent role removal while a newly approved business intent commits.
    if user is None or user.status != 'active':
        return False
    roles = set(db.scalars(select(Role.role_code).join(user_roles, Role.id == user_roles.c.role_id)
                           .where(user_roles.c.user_id == user.id).with_for_update(read=True)).all())
    return bool(roles.intersection(tool.allowed_roles))


def prepare_agent_operation(user_id, conversation_id, run_id, call, *, fence=None, observations=None):
    tool = build_registry(enable_writes=True).get(call.get('name'))
    call = {**call, 'id':audit.call_id(call.get('id'))}
    if not tool or tool.risk_level != 'write' or tool.internal != bool(fence):
        audit.record_rejection(user_id, conversation_id, run_id, call, 'FORBIDDEN')
        return {'ok':False,'message':'操作不可用'}
    with SessionLocal() as db:
        user = db.get(User,user_id)
        if not user or not audit.start_write(db,user,tool,run_id,conversation_id,call['id'],call.get('args')):
            return {'ok':False,'message':'操作参数无效、无权限或申请已处理，请核对操作记录。'}
    result = {'ok':False,'message':'预检查不可用，未提交操作。'}
    try:
        if tool.name == 'plan_instance_operations':
            from app.agent.operation_plans import propose
            result = propose(user_id,conversation_id,run_id,call['args'],observations or {},call_id=call['id'])
        else:
            result = _prepare(user_id,conversation_id,run_id,call,fence,observations or {})
        return result
    finally:
        if not result.get('operation_id') and not result.get('plan_id'):
            audit.finish_write(run_id,call['id'],result,fence)


def _prepare(user_id,conversation_id,run_id,call,fence,observations):
    registry = build_registry(enable_writes=True)
    tool = registry.get(call.get('name'))
    if tool is None or tool.name == 'plan_instance_operations' or not tool.enabled or tool.risk_level != 'write' or not tool.requires_approval:
        return {'ok': False, 'message': '操作不可用'}
    action = WRITES[tool.name][0] if tool.name in WRITES else 'image_build' if tool.name == 'prepare_image_build' else tool.name.removesuffix('_instance')
    with SessionLocal() as db:
        try:
            user = db.scalars(select(User).options(selectinload(User.roles)).where(User.id == user_id)).first()
            if user is None or not allowed_for_user(user, tool):
                return {'ok': False, 'message': '没有权限执行该操作'}
            args = tool.input_schema.model_validate(call.get('args'))
            if action in ACTIONS:
                if db.scalar(select(OperationAudit.id).where(OperationAudit.active_target==
                        payload_hash([args.kind,args.namespace,args.name]))) is not None:
                    return {'ok':False,'message':'该目标已有待核验操作，请先查看业务操作审计。','code':'TARGET_BUSY'}
                observed = observations.get('platform',{}).get((args.kind,args.namespace,args.name))
                try:
                    snapshot, _ = platform.preflight(db,user,args,observed)
                except platform.InvalidChange as exc:
                    return {'ok':False,'message':str(exc)}
                except Exception:
                    return {'ok':False,'message':'平台目标已变化或试运行未通过，请重新查询。'}
                if not snapshot:
                    return {'ok':True,'message':'当前值与申请一致，无需修改。'}
            elif action == 'image_build':
                db.rollback()
                inputs = builds.prepare_inputs(db, args)
            else:
                snapshot = check_operation(db, user, action, args.model_dump())
            # Preflight may release its read transaction. Lock in the same order as run creation.
            conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id).with_for_update()).first()
            run = db.scalars(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id,
                AgentRun.conversation_id == conversation_id).with_for_update()).first()
            user = db.scalars(select(User).options(selectinload(User.roles)).where(User.id == user_id)
                              .with_for_update(read=True).execution_options(populate_existing=True)).first()
            if (conversation is None or conversation.active_run_id != run_id or run is None or
                    run.cancel_requested_at or not _current_authorized(db, user, tool) or
                    (action not in ACTIONS and action != 'image_build' and (user.namespace_name != snapshot['namespace'] or user.namespace_status != 'ready'))):
                raise OperationConflict('authorization or run changed')
            if fence and (run.lease_owner != fence[0] or run.execution_epoch != fence[1]
                          or not run.lease_until or run.lease_until <= utcnow()):
                raise OperationConflict('lease changed')
            from app.services.agent_model_binding import resolve_run_model
            resolve_run_model(db, user_id, run_id, 'llm')
            if action == 'image_build':
                result = builds.plan(db, user, args, run=run, call_id=call.get('id'), inputs=inputs)
                if result['result'] != 'new_build':
                    if result['result'] == 'reusable':
                        message = f"已有相同镜像 #{result['image_id']}，" + ('已启用' if result['is_active'] else '尚未启用')
                        message += '。' + result['target_image_ref']
                    else:
                        message = f"已有相同构建任务 #{result['task']['id']}，状态 {result['task']['status']}，未重复提交。"
                    return {'ok': True, 'message': message}
                operation_id = result['operation_id']
            else:
                operation = prepare_operation(db, user=user, run=run, tool_call_id=call.get('id'), action=action,
                    payload=snapshot, resource_name=snapshot['resource_name'], namespace=snapshot['namespace'],
                    ttl_seconds=settings.agent_approval_ttl_seconds, plan_item_id=call['id'] if fence else None)
                operation_id = operation.operation_id
            updated = db.execute(update(AgentToolExecution).where(
                AgentToolExecution.attempt_key == audit.attempt_key(run_id,call['id']),
                AgentToolExecution.execution_status == 'started', AgentToolExecution.tool_name == tool.name)
                .values(operation_id=operation_id,execution_status='awaiting_approval'))
            if updated.rowcount != 1:
                raise OperationConflict('attempt changed')
            db.commit()
            return {'ok': True, 'operation_id': operation_id}
        except ModelConfigError:
            db.rollback()
            return {'ok': False, 'message': '原任务绑定的个人模型已失效，请重新配置并发起操作'}
        except BuildError as error:
            db.rollback()
            return {'ok': False, 'message': str(error)}
        except PreflightError as error:
            db.rollback()
            return {'ok': False, 'message': error.message, 'code': error.code, 'details': error.details}
        except QuotaError as error:
            db.rollback()
            return {'ok': False, 'message': error.message, 'code': error.code}
        except (ValidationError, TypeError, ValueError, IntegrityError, OperationConflict):
            db.rollback()
            return {'ok': False, 'message': '操作参数无效或状态已变化，请重新发起'}


def execute_agent_operation(user_id, conversation_id, run_id, operation_id, lease_owner, epoch):
    """Execute a lifecycle intent after rechecking identity, snapshot and fencing token."""
    from fastapi import HTTPException
    from app.services.instance_application_service import (_set_lifecycle, delete_instance_intent, inspect_lifecycle,
        create_instance_intent, provision_created_instance)
    from app.services.instance_service import make_instance_clients
    from app.schemas.instance import InstanceCreate
    with SessionLocal() as db:
        try:
            user = db.scalars(select(User).options(selectinload(User.roles)).where(User.id == user_id)).first()
            initial = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
                OperationAudit.actor_user_id == user_id, OperationAudit.run_id == run_id)).first()
            if user is None or initial is None:
                raise OperationNotFound()
            tool_name = ACTIONS[initial.action_type] if initial.action_type in ACTIONS else 'prepare_image_build' if initial.action_type == 'image_build' else initial.action_type + '_instance'
            tool = build_registry(enable_writes=True).get(tool_name)
            if tool is None or not allowed_for_user(user, tool):
                raise OperationConflict('authorization changed')
            action, snapshot = initial.action_type, initial.request_payload
            if initial.intent_committed_at is not None:
                return {'ok': True, 'message': '该操作已提交，请查看操作记录'}
            if action in ACTIONS:
                if (initial.payload_hash != payload_hash(snapshot) or initial.approval_status != 'approved'
                        or initial.approved_by_user_id != user_id or initial.execution_status != 'pending'
                        or not initial.expires_at or initial.expires_at <= utcnow()):
                    raise OperationConflict('invalid approval')
                args = tool.input_schema.model_validate(snapshot['arguments'])
                checked, patch = platform.preflight(db,user,args,snapshot['platform_preview'])
                if checked != snapshot:
                    raise OperationConflict('platform target changed')
            if action not in ACTIONS and action != 'image_build' and check_operation(db, user, action, snapshot['arguments']) != snapshot:
                raise OperationConflict('operation target changed')
            core, apps = make_instance_clients() if action == 'create' else (None, None)
            inspected = None
            if getattr(initial, 'plan_item_id', None) and action in ('start', 'stop', 'restart'):
                # Do Kubernetes reads before taking shared conversation/run locks.
                target = db.get(Instance, snapshot['arguments']['instance_id'])
                inspected = inspect_lifecycle(target, action, user)
            conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id).with_for_update()).first()
            run = db.scalars(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id,
                AgentRun.conversation_id == conversation_id).with_for_update().execution_options(populate_existing=True)).first()
            operation = approved_operation_for_execution(db, user_id, operation_id)
            user = db.scalars(select(User).options(selectinload(User.roles)).where(User.id == user_id)
                              .with_for_update(read=True).execution_options(populate_existing=True)).first()
            if (not conversation or conversation.active_run_id != run_id or not run or
                    run.status not in ('running', 'resume_pending') or operation.run_id != run_id or
                    run.lease_owner != lease_owner or run.execution_epoch != epoch or not run.lease_until or
                    run.lease_until <= utcnow() or run.cancel_requested_at or not user or
                    not _current_authorized(db, user, tool) or (action not in ACTIONS and action != 'image_build' and (
                        user.namespace_name != snapshot['namespace'] or user.namespace_status != 'ready' or
                        user.namespace_name != user.username))):
                raise OperationConflict('authorization or lease changed')
            if operation.intent_committed_at is not None:
                return {'ok': True, 'message': '该操作已提交，请查看操作记录'}
            # A revoked run-bound credential must never authorize a new intent.
            # The user row is held for the remainder of the transaction, so a
            # concurrent revocation cannot race the following commit.
            from app.services.agent_model_binding import resolve_run_model
            resolve_run_model(db, user_id, run_id, 'llm')
            if operation.request_payload != snapshot or operation.action_type != action:
                raise OperationConflict('approved payload changed')
            if getattr(run, 'graph_version', None) == 'multi-op-v1' or getattr(operation, 'plan_item_id', None):
                from app.models.agent import AgentOperationPlan as Plan, AgentOperationPlanItem as Item
                item = db.scalar(select(Item).join(Plan).where(Plan.run_id == run_id, Plan.user_id == user_id,
                    Plan.status == 'executing', Item.id == operation.plan_item_id, Item.operation_id == operation_id,
                    Item.action_type == action, Item.status == 'executing').with_for_update())
                if not item or run.graph_version != 'multi-op-v1':
                    raise OperationConflict('plan is not executing this item')
            if action in ACTIONS:
                if (operation.target_user_id is not None or operation.resource_name != args.name
                        or operation.namespace_snapshot != args.namespace or operation.actor_role_snapshot != 'admin'
                        or operation.resource_type != ('pod' if args.kind == 'Pod' else 'controller')
                        or not operation.approved_at or not operation.decision_at):
                    raise OperationConflict('approval target mismatch')
                workspace = db.scalar(select(User.id).where(User.namespace_name==args.namespace)
                    .limit(1).with_for_update(read=True))
                if workspace is not None or operation.expires_at <= utcnow() or run.lease_until <= utcnow():
                    raise OperationConflict('expired or workspace changed')
                return platform.submit(db, run, operation, args, patch)
            if action == 'image_build':
                task = builds.enqueue(db, user, operation)
                message = f'镜像构建任务 #{task.id} 已排队，可在镜像管理查看进度、扫描和登记结果。'
                db.commit()
                return {'ok': True, 'message': message}
            if action == 'create':
                body = InstanceCreate.model_validate(snapshot['arguments'])
                quota = lock_user_quota(db, user_id)
                check_synced(quota)
                if quota.quota_version != snapshot['quota_version']:
                    raise OperationConflict('quota changed')
                image = db.scalars(select(ContainerImage).where(ContainerImage.id == body.image_id)
                    .with_for_update().execution_options(populate_existing=True)).first()
                prefix = settings.registry_image_prefix.rstrip('/') + '/' + settings.registry_repository_prefix.strip('/') + '/'
                if image is None or not image.is_active or not image.image_ref.startswith(prefix):
                    raise OperationConflict('image unavailable')
                actual_hash = payload_hash({'image_ref': image.image_ref, 'ssh_supported': image.ssh_supported,
                    'image_pull_policy': image.image_pull_policy, 'startup_command': image.startup_command,
                    'startup_args': image.startup_args})
                if actual_hash != snapshot['image_hash'] or (body.ssh_enabled and not image.ssh_supported):
                    raise OperationConflict('image changed')
                instance_id, image_snapshot = create_instance_intent(db, user, body, quota, image, operation)
                provision_created_instance(db, user, instance_id, image_snapshot, core, apps)
                return {'ok': True, 'message': '实例创建请求已受理，实际状态请查看实例列表'}
            if action == 'delete':
                result = delete_instance_intent(snapshot['arguments']['instance_id'], user, db, operation)
            else:
                result = _set_lifecycle(snapshot['arguments']['instance_id'], action, user, db, operation, inspected=inspected)
            return {'ok': True, 'message': result['message']}
        except ModelConfigError:
            db.rollback()
            reason = '原任务绑定的个人模型已失效，请重新配置并发起操作'
            _record_outcome(db, run_id, operation_id, lease_owner, epoch, uncertain=False, reason=reason,
                            error_code='MODEL_CONFIG_UNAVAILABLE')
            return {'ok': False, 'message': reason}
        except (PreflightError, ValidationError, QuotaError, IntegrityError, OperationConflict, OperationNotFound, KeyError, TypeError, ValueError):
            db.rollback()
            _record_outcome(db, run_id, operation_id, lease_owner, epoch, uncertain=False)
            return {'ok': False, 'message': '操作条件已变化，请重新发起'}
        except HTTPException as error:
            # A timed-out Kubernetes request may have been accepted; never retry the intent here.
            db.rollback()
            _record_outcome(db, run_id, operation_id, lease_owner, epoch, uncertain=True,
                            reason='Kubernetes API 暂不可用' if error.status_code == 503 else '操作条件已变化')
            return {'ok': False, 'message': '操作未完成或结果待确认，请查看操作记录'}
        except Exception:
            db.rollback()
            _record_outcome(db, run_id, operation_id, lease_owner, epoch, uncertain=True)
            return {'ok': False, 'message': '操作未完成或结果待确认，请查看操作记录'}


def _record_outcome(db, run_id, operation_id, owner, epoch, *, uncertain, reason='操作条件已变化，请重新发起',
                    error_code='CONDITIONS_CHANGED'):
    """Record only a still-fenced result; never reissue a committed intent."""
    run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
    if not run or run.lease_owner != owner or run.execution_epoch != epoch or not run.lease_until or run.lease_until <= utcnow():
        db.rollback()
        return
    operation = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.run_id == run_id).with_for_update()).first()
    if operation is None:
        db.rollback()
        return
    if operation.intent_committed_at:
        if uncertain and operation.execution_status == 'accepted':
            operation.execution_status = 'unknown'
            operation.error_code = 'EXTERNAL_RESULT_UNKNOWN'
    elif operation.approval_status == 'approved' and operation.execution_status == 'pending':
        operation.execution_status = 'blocked'
        operation.error_code = error_code
        operation.result_summary = reason
        operation.finished_at = utcnow()
        db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == operation_id)
                   .values(execution_status='failed', error_code=operation.error_code, finished_at=utcnow()))
    db.commit()
