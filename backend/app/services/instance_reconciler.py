from app.services.system_logs import observe as observe_event, emit_event
import logging
from datetime import datetime, timezone
from sqlalchemy import or_, select, update
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Instance, User, UserResourceQuota
from app.models.agent import OperationAudit
from app.services.instance_lifecycle import cleanup_instance, instance_pods, scale_instance, restart_instance, _deployment, read_optional, verify_ownership, OwnershipError, WorkloadNotFound
from app.services.instance_service import make_instance_clients
from kubernetes import client
from app.services.resource_quota_service import (lock_user_quota, release_instance_resources, QuotaError,
    reconcile_resource_quotas, audit_resource_quotas)

logger = logging.getLogger('uvicorn.error')


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def pod_ready(pod):
    metadata = getattr(pod, 'metadata', None)
    return not getattr(metadata, 'deletion_timestamp', None) and any(
        condition.type == 'Ready' and condition.status == 'True' for condition in (pod.status.conditions or []))


def _finish_operation(db, instance, status, error_code=None):
    operation_id = getattr(instance, 'active_operation_id', None)
    if not operation_id:
        return
    audit = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.resource_id == instance.id).with_for_update()).first()
    if audit is None or (audit.execution_status not in ('accepted', 'executing', 'unknown')
                         and not (audit.execution_status == 'failed' and status == 'failed')):
        return
    was_unknown = audit.execution_status == 'unknown'
    audit.execution_status = status
    audit.error_code = error_code
    audit.finished_at = getattr(audit, 'finished_at', None) or utcnow()
    audit.after_state = {'creation_status': instance.creation_status,
                         'desired_state': instance.desired_state, 'operation_status': instance.operation_status}
    if was_unknown and getattr(audit, 'plan_item_id', None):
        # A later observation may resolve the audit, but never unlock a dependency
        # after an uncertain submission, even if the scheduler was offline.
        audit.after_state = {**audit.after_state, 'was_unknown': True}
    # Repeated UI requests point to the original operation; close them when
    # the reconciler observes that operation's terminal state.
    db.execute(update(OperationAudit).where(OperationAudit.resource_id == instance.id,
        OperationAudit.source == 'ui', OperationAudit.intent_committed_at.is_(None),
        OperationAudit.execution_status.in_(['accepted', 'unknown']),
        OperationAudit.before_state['related_operation_id'].as_string() == operation_id)
        .values(execution_status=status, error_code=error_code, finished_at=audit.finished_at,
                result_summary='关联操作已完成' if status == 'succeeded' else '关联操作失败'))
    instance.active_operation_id = None


def _mark_operation_failed(db, instance, error_code):
    operation_id = getattr(instance, 'active_operation_id', None)
    if not operation_id:
        return
    audit = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.resource_id == instance.id).with_for_update()).first()
    if audit is not None and audit.execution_status in ('accepted', 'executing', 'unknown'):
        audit.execution_status = 'failed'
        audit.error_code = error_code
        audit.finished_at = utcnow()


def _mark_operation_unknown(db, instance, error_code):
    operation_id = getattr(instance, 'active_operation_id', None)
    if not operation_id:
        return
    audit = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id,
        OperationAudit.resource_id == instance.id).with_for_update()).first()
    if audit is not None and audit.execution_status in ('accepted', 'executing', 'unknown'):
        audit.execution_status = 'unknown'
        audit.error_code = error_code


def reconcile_one(db, user, instance, core, apps, now):
    if instance.operation_status in ('deleting', 'cleanup_pending'):
        if instance.cleanup_action == 'user_delete' and getattr(instance, 'active_operation_id', None):
            uncertain = db.scalar(select(OperationAudit.plan_item_id).where(
                OperationAudit.operation_id == instance.active_operation_id,
                OperationAudit.execution_status == 'unknown'))
            if uncertain:
                return
        if instance.cleanup_action not in ('user_delete', 'creation_failure') or (instance.cleanup_action == 'creation_failure' and instance.creation_status != 'failed'):
            instance.operation_error_code = 'invalid_cleanup_state'
            return
        try:
            if cleanup_instance(user, instance, core, apps):
                # Keep reservation until Kubernetes has confirmed every object is gone.
                # A savepoint prevents a caught release error from committing partial counters.
                with db.begin_nested():
                    quota = lock_user_quota(db, instance.user_id)
                    release_instance_resources(db, quota, instance)
                    db.flush()  # Allocation FK is RESTRICT; delete it before its instance.
                    if instance.cleanup_action == 'user_delete':
                        _finish_operation(db, instance, 'succeeded')
                        db.delete(instance)
                    elif instance.cleanup_action == 'creation_failure':
                        db.info.setdefault('events',[]).append(('instance','cleanup_verified','compensation_verified',
                            dict(namespace=user.namespace_name,resource_id=instance.pvc_name,target_user_id=instance.user_id)))
                        instance.operation_status = 'idle'
                        instance.cleanup_action = None
                        instance.operation_error_code = None
                        _finish_operation(db, instance, 'failed', instance.failure_code or 'creation_failed')
            else:
                instance.operation_status = 'cleanup_pending'
        except QuotaError as error:
            instance.operation_status = 'cleanup_pending'
            instance.operation_error_code = error.code
        except OwnershipError:
            instance.operation_status = 'cleanup_pending'
            instance.operation_error_code = 'ownership_conflict'
        except Exception as exc:
            if instance.cleanup_action=='creation_failure':
                emit_event('instance','cleanup_retry','compensation_failed',error=exc,resource_id=instance.pvc_name,
                           target_user_id=instance.user_id,namespace=user.namespace_name)
            instance.operation_status = 'cleanup_pending'
            instance.operation_error_code = 'cleanup_retry'
            if instance.cleanup_action == 'user_delete' and getattr(instance, 'active_operation_id', None):
                if db.scalar(select(OperationAudit.plan_item_id).where(
                        OperationAudit.operation_id == instance.active_operation_id)):
                    instance.operation_error_code = 'EXTERNAL_RESULT_UNKNOWN'
                    _mark_operation_unknown(db, instance, instance.operation_error_code)
        return

    if instance.creation_status == 'provisioning':
        pods = instance_pods(core, user, instance)
        if any(pod_ready(pod) for pod in pods):
            for pod in (pod for pod in pods if pod_ready(pod)):
                verify_ownership(pod, user, instance)
            deployment = read_optional(apps.read_namespaced_deployment, instance.deployment_name, user.namespace_name)
            pvc = read_optional(core.read_namespaced_persistent_volume_claim, instance.pvc_name, user.namespace_name)
            if deployment is not None and pvc is not None:
                verify_ownership(deployment, user, instance)
                verify_ownership(pvc, user, instance)
                ready = True
                if getattr(instance, 'ssh_enabled', False):
                    name = f'mp-{instance.id}-ssh'
                    network = client.NetworkingV1Api()
                    resources = [read_optional(core.read_namespaced_service, name, user.namespace_name),
                                 read_optional(core.read_namespaced_secret, name, user.namespace_name),
                                 read_optional(network.read_namespaced_network_policy, name + '-ingress', user.namespace_name)]
                    ready = all(resource is not None for resource in resources)
                    if ready:
                        for resource in resources:
                            verify_ownership(resource, user, instance)
                if ready:
                    instance.creation_status = 'created'
                    instance.operation_status = 'idle'
                    instance.failure_code = None
                    _finish_operation(db, instance, 'succeeded')
                    return
        if instance.provisioning_started_at and (now - instance.provisioning_started_at).total_seconds() >= settings.instance_provisioning_timeout_seconds:
            instance.creation_status = 'failed'
            instance.failure_code = 'provisioning_timeout'
            instance.operation_status = 'cleanup_pending'
            instance.cleanup_action = 'creation_failure'
            _mark_operation_failed(db, instance, 'provisioning_timeout')
        return

    if instance.creation_status != 'created' or instance.operation_status not in ('starting', 'stopping', 'restarting'):
        return
    deployment = _deployment(user, instance, apps)
    pods = instance_pods(core, user, instance)
    # Plan requests are submitted exactly once. A crash or timeout after the intent
    # commit must never turn a read of stale replicas into a second mutation.
    operation_id = getattr(instance, 'active_operation_id', None)
    observe_only = operation_id and db.scalar(select(OperationAudit.plan_item_id).where(
        OperationAudit.operation_id == operation_id, OperationAudit.resource_id == instance.id))
    if instance.operation_status == 'stopping':
        if deployment.spec.replicas != 0:
            if not observe_only:
                scale_instance(user, instance, apps, 0)
        elif not pods:
            instance.operation_status = 'idle'
    elif instance.operation_status == 'starting':
        if deployment.spec.replicas != 1:
            if not observe_only:
                scale_instance(user, instance, apps, 1)
        elif any(pod_ready(pod) for pod in pods):
            instance.operation_status = 'idle'
    else:
        stamp = instance.operation_started_at.replace(tzinfo=timezone.utc).isoformat()
        annotations = deployment.spec.template.metadata.annotations or {}
        if annotations.get('mini-paas.io/restarted-at') != stamp:
            if not observe_only:
                restart_instance(user, instance, apps, stamp)
        elif any(pod_ready(p) and p.metadata.creation_timestamp and
                 (p.metadata.annotations or {}).get('mini-paas.io/restarted-at') == stamp and
                 p.metadata.creation_timestamp.replace(tzinfo=None) >= instance.operation_started_at for p in pods):
            instance.operation_status = 'idle'
    if instance.operation_status == 'idle':
        instance.operation_error_code = None
        _finish_operation(db, instance, 'succeeded')
    elif (observe_only or instance.operation_status in ('starting', 'restarting')) and instance.operation_started_at and (now - instance.operation_started_at).total_seconds() >= settings.instance_provisioning_timeout_seconds:
        instance.operation_error_code = 'operation_timeout'
        _mark_operation_unknown(db, instance, 'operation_timeout')
        if not getattr(instance, 'active_operation_id', None):
            instance.operation_status = 'idle'


@observe_event('instance', 'kubernetes', success='completed')
def reconcile_instances():
    reconcile_resource_quotas() # 确保所有用户的资源配额与实际使用情况一致，释放未使用的资源并更新数据库中的配额记录
    try:
        core, apps = make_instance_clients() # 创建 Kubernetes API 客户端，用于与集群交互，管理实例的生命周期
    except Exception:
        audit_resource_quotas()
        raise
    # Select IDs first; each instance is then independently locked and committed.
    with SessionLocal() as db:
        ids = list(db.execute(select(Instance.id, Instance.user_id, Instance.operation_status).where(or_(Instance.creation_status == 'provisioning',
            Instance.operation_status.in_(['starting', 'stopping', 'restarting', 'deleting', 'cleanup_pending'])))
            .order_by(Instance.updated_at, Instance.id).limit(settings.instance_reconcile_batch_size)).all())
    for instance_id, user_id, selected_status in ids:
        with SessionLocal() as db:
            try:
                # Only cleanup releases quota. Claim quota first for cleanup candidates;
                # ordinary readiness/rollout reconciliation need not hold a quota lock.
                cleanup_candidate = selected_status in ('deleting', 'cleanup_pending')
                if cleanup_candidate:
                    quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)
                                       .with_for_update(skip_locked=True)).first()
                    if quota is None:
                        continue
                instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user_id)
                                      .with_for_update(skip_locked=True)).first()
                if instance is None:
                    continue
                # The unlocked candidate scan may have raced with deletion. Never take
                # quota after instance; release and let the next scan claim it in order.
                if not cleanup_candidate and instance.operation_status in ('deleting', 'cleanup_pending'):
                    db.rollback()
                    continue
                user = db.get(User, instance.user_id)
                if user is None:
                    continue
                try:
                    reconcile_one(db, user, instance, core, apps, utcnow())
                except (OwnershipError, WorkloadNotFound) as error:
                    instance.operation_error_code = 'ownership_conflict' if isinstance(error, OwnershipError) else 'workload_not_found'
                    if (instance.creation_status == 'created' and instance.operation_status in ('starting', 'restarting')
                            and instance.operation_started_at and
                            (utcnow() - instance.operation_started_at).total_seconds() >= settings.instance_provisioning_timeout_seconds):
                        _mark_operation_unknown(db, instance, instance.operation_error_code)
                        if not getattr(instance, 'active_operation_id', None):
                            instance.operation_status = 'idle'
                except Exception as error:
                    instance.operation_error_code = 'kubernetes_unavailable'
                    logger.warning('Instance reconciliation API error: %s', type(error).__name__)
                if instance not in db.deleted:
                    # Rotate pending records so a full batch cannot starve newer work.
                    instance.updated_at = utcnow()
                db.commit()
            except Exception as error:
                db.rollback()
                logger.warning('Instance reconciliation failed: %s', type(error).__name__)
    audit_resource_quotas()
