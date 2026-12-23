"""Audit authenticated UI operations, including pre-intent business rejections."""
import inspect
import logging
from functools import wraps
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.agent.runs import utcnow
from app.models.agent import OperationAudit
from app.services.operation_service import payload_hash

logger = logging.getLogger('uvicorn.error')


def audit_ui_operation(action, *, cross_user=False):
    def decorate(function):
        signature = inspect.signature(function)

        @wraps(function)
        def audited(*args, **kwargs):
            bound = signature.bind(*args, **kwargs)
            db, user = bound.arguments['db'], bound.arguments['user']
            info = getattr(db, 'info', None)
            if not isinstance(info, dict):
                return function(*args, **kwargs)
            operation_id = str(uuid4())
            actor_id, actor_name, namespace = user.id, user.username, user.namespace_name
            instance_id = bound.arguments.get('instance_id')
            body = bound.arguments.get('body')
            name = getattr(body, 'name', None) if body is not None else None
            request = {key: value for key, value in {'instance_id': instance_id, 'name': name}.items()
                       if value is not None}
            previous = info.get('ui_operation_id')
            previous_status = info.get('ui_noop_status')
            previous_related = info.get('ui_related_operation_id')
            previous_target = info.get('ui_target')
            info['ui_operation_id'] = operation_id
            info.pop('ui_noop_status', None)
            info.pop('ui_related_operation_id', None)
            info.pop('ui_target', None)

            def persist_if_no_intent(status, code=None):
                # A prior intent may have committed even when the Kubernetes request
                # timed out. Look up this request's UUID after ending the transaction.
                db.rollback()
                target = info.get('ui_target') or ({'id': None, 'name': None, 'namespace': None, 'resource_name': None}
                    if cross_user else {'id': actor_id, 'name': actor_name, 'namespace': namespace, 'resource_name': name})
                existing = db.scalars(select(OperationAudit.id).where(
                    OperationAudit.operation_id == operation_id)).first()
                if existing is not None:
                    return
                related_id = info.get('ui_related_operation_id') if status == 'accepted' else None
                if related_id:
                    related = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == related_id,
                        OperationAudit.target_user_id == target['id'], OperationAudit.resource_id == instance_id)
                        .with_for_update()).first()
                    if related is None:
                        related_id = None
                    elif related.execution_status in ('succeeded', 'failed', 'unknown'):
                        status = related.execution_status
                now = utcnow()
                db.add(OperationAudit(operation_id=operation_id, actor_user_id=actor_id, target_user_id=target['id'],
                    actor_name_snapshot=actor_name, target_name_snapshot=target['name'], source='ui', action_type=action,
                    resource_type='instance', resource_id=instance_id, resource_name=target.get('resource_name') or name,
                    namespace_snapshot=target['namespace'], request_payload=request, payload_hash=payload_hash(request),
                    approval_status='not_required', execution_status=status,
                    before_state={'related_operation_id': related_id} if related_id else None,
                    result_summary={'succeeded': '操作未改变实例状态', 'accepted': '请求已由进行中的操作接纳', 'unknown': '关联操作结果待确认',
                                    'blocked': '请求被业务校验阻断',
                                    'failed': '关联操作失败' if related_id else '服务暂不可用'}[status],
                    error_code=code, started_at=now, finished_at=None if status in ('accepted', 'unknown') else now))
                db.commit()

            try:
                try:
                    result = function(*args, **kwargs)
                except HTTPException as error:
                    try:
                        persist_if_no_intent('failed' if error.status_code >= 500 else 'blocked',
                                             'HTTP_' + str(error.status_code))
                    except Exception as audit_error:
                        db.rollback()
                        logger.warning('UI operation audit unavailable: %s', type(audit_error).__name__)
                    raise
                try:
                    persist_if_no_intent(info.get('ui_noop_status') or 'succeeded')
                except Exception as audit_error:
                    db.rollback()
                    logger.warning('UI operation audit unavailable: %s', type(audit_error).__name__)
                return result
            finally:
                if previous is None:
                    info.pop('ui_operation_id', None)
                else:
                    info['ui_operation_id'] = previous
                if previous_status is None:
                    info.pop('ui_noop_status', None)
                else:
                    info['ui_noop_status'] = previous_status
                if previous_related is None:
                    info.pop('ui_related_operation_id', None)
                else:
                    info['ui_related_operation_id'] = previous_related
                if previous_target is None:
                    info.pop('ui_target', None)
                else:
                    info['ui_target'] = previous_target
        return audited
    return decorate
