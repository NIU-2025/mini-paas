import logging
from datetime import datetime, timezone
from sqlalchemy import or_, select
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Instance, User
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


def reconcile_one(db, user, instance, core, apps, now):
    if instance.operation_status in ('deleting', 'cleanup_pending'):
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
                        db.delete(instance)
                    elif instance.cleanup_action == 'creation_failure':
                        instance.operation_status = 'idle'
                        instance.cleanup_action = None
                        instance.operation_error_code = None
            else:
                instance.operation_status = 'cleanup_pending'
        except QuotaError as error:
            instance.operation_status = 'cleanup_pending'
            instance.operation_error_code = error.code
        except OwnershipError:
            instance.operation_status = 'cleanup_pending'
            instance.operation_error_code = 'ownership_conflict'
        except Exception:
            instance.operation_status = 'cleanup_pending'
            instance.operation_error_code = 'cleanup_retry'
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
                    return
        if instance.provisioning_started_at and (now - instance.provisioning_started_at).total_seconds() >= settings.instance_provisioning_timeout_seconds:
            instance.creation_status = 'failed'
            instance.failure_code = 'provisioning_timeout'
            instance.operation_status = 'cleanup_pending'
            instance.cleanup_action = 'creation_failure'
        return

    if instance.creation_status != 'created' or instance.operation_status not in ('starting', 'stopping', 'restarting'):
        return
    deployment = _deployment(user, instance, apps)
    pods = instance_pods(core, user, instance)
    if instance.operation_status == 'stopping':
        if deployment.spec.replicas != 0:
            scale_instance(user, instance, apps, 0)
        elif not pods:
            instance.operation_status = 'idle'
    elif instance.operation_status == 'starting':
        if deployment.spec.replicas != 1:
            scale_instance(user, instance, apps, 1)
        elif any(pod_ready(pod) for pod in pods):
            instance.operation_status = 'idle'
    else:
        stamp = instance.operation_started_at.replace(tzinfo=timezone.utc).isoformat()
        annotations = deployment.spec.template.metadata.annotations or {}
        if annotations.get('mini-paas.io/restarted-at') != stamp:
            restart_instance(user, instance, apps, stamp)
        elif any(pod_ready(p) and p.metadata.creation_timestamp and
                 (p.metadata.annotations or {}).get('mini-paas.io/restarted-at') == stamp and
                 p.metadata.creation_timestamp.replace(tzinfo=None) >= instance.operation_started_at for p in pods):
            instance.operation_status = 'idle'
    if instance.operation_status == 'idle':
        instance.operation_error_code = None
    elif instance.operation_status in ('starting', 'restarting') and instance.operation_started_at and (now - instance.operation_started_at).total_seconds() >= settings.instance_provisioning_timeout_seconds:
        instance.operation_status = 'idle'
        instance.operation_error_code = 'operation_timeout'


def reconcile_instances():
    reconcile_resource_quotas()
    try:
        core, apps = make_instance_clients()
    except Exception:
        audit_resource_quotas()
        raise
    # Select IDs first; each instance is then independently locked and committed.
    with SessionLocal() as db:
        ids = list(db.scalars(select(Instance.id).where(or_(Instance.creation_status == 'provisioning',
            Instance.operation_status.in_(['starting', 'stopping', 'restarting', 'deleting', 'cleanup_pending'])))
            .order_by(Instance.updated_at, Instance.id).limit(settings.instance_reconcile_batch_size)).all())
    for instance_id in ids:
        with SessionLocal() as db:
            try:
                instance = db.scalars(select(Instance).where(Instance.id == instance_id).with_for_update(skip_locked=True)).first()
                if instance is None:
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
