from app.services.system_logs import observe as observe_event
from types import SimpleNamespace
from contextlib import contextmanager
from datetime import datetime, timezone
from sqlalchemy import func, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session
import logging
from app.core.config import settings
from app.models import InstanceResourceAllocation, UserResourceQuota

logger = logging.getLogger('uvicorn.error')


class QuotaError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(code)


@contextmanager
def quota_sync_guard(bind, user_id):
    """Serialize Kubernetes quota writers per user without locking the quota row."""
    engine = bind.engine if isinstance(bind, Connection) else bind
    with engine.connect() as connection:
        name = f'mini-paas-quota-{user_id}'
        acquired = connection.execute(text('SELECT GET_LOCK(:name, 3)'), {'name': name}).scalar()
        connection.commit()
        if acquired != 1:
            raise QuotaError('resource_quota_sync_busy', '配额同步繁忙')
        try:
            yield connection
        finally:
            connection.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': name})
            connection.commit()


def quota_snapshot(q):
    fields = ('user_id', 'cpu_quota_millicores', 'memory_quota_mib', 'storage_quota_gib',
              'cpu_allocated_millicores', 'memory_allocated_mib', 'storage_allocated_gib',
              'k8s_sync_status', 'quota_version', 'k8s_synced_version')
    return SimpleNamespace(**{field: getattr(q, field) for field in fields})


def build_namespace_resource_quota(q):
    return {'metadata': {'name': 'mini-paas-quota'}, 'spec': {'hard': {
        'requests.cpu': f'{q.cpu_quota_millicores}m', 'limits.cpu': f'{q.cpu_quota_millicores}m',
        'requests.memory': f'{q.memory_quota_mib}Mi', 'limits.memory': f'{q.memory_quota_mib}Mi',
        'requests.storage': f'{q.storage_quota_gib}Gi', 'pods': str(settings.user_namespace_quota_pods),
        'persistentvolumeclaims': str(settings.user_namespace_quota_pvcs)}}}


def get_user_quota_snapshot(db, user_id):
    quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)).first()
    if quota is None:
        raise QuotaError('resource_quota_missing', '用户配额不存在')
    return quota_snapshot(quota)


def lock_user_quota(db, user_id):
    quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id).with_for_update()).first()
    if quota is None:
        raise QuotaError('resource_quota_missing', '用户配额不存在')
    return quota


def check_synced(quota):
    if quota.k8s_sync_status == 'error':
        raise QuotaError('resource_quota_sync_error', '资源配额同步异常')
    if quota.k8s_sync_status != 'synced' or quota.quota_version != quota.k8s_synced_version:
        raise QuotaError('resource_quota_sync_pending', '资源配额正在同步')


@observe_event('quota', None, success='completed')
def reserve_instance_resources(db, quota, instance, cpu, memory, storage):
    if quota.user_id != instance.user_id or min(cpu, memory, storage) <= 0:
        raise QuotaError('resource_allocation_invalid', '资源预留参数无效')
    check_synced(quota)
    if (quota.cpu_allocated_millicores + cpu > quota.cpu_quota_millicores or
        quota.memory_allocated_mib + memory > quota.memory_quota_mib or
        quota.storage_allocated_gib + storage > quota.storage_quota_gib):
        raise QuotaError('resource_quota_exceeded', '资源配额不足')
    allocation = InstanceResourceAllocation(instance_id=instance.id, user_id=instance.user_id,
        cpu_millicores=cpu, memory_mib=memory, storage_gib=storage)
    db.add(allocation)
    quota.cpu_allocated_millicores += cpu
    quota.memory_allocated_mib += memory
    quota.storage_allocated_gib += storage


@observe_event('quota', None, success='completed')
def release_instance_resources(db, quota, instance):
    if quota.user_id != instance.user_id:
        raise QuotaError('resource_allocation_owner_mismatch', '资源归属异常')
    allocation = db.scalars(select(InstanceResourceAllocation).where(
        InstanceResourceAllocation.instance_id == instance.id).with_for_update()).first()
    if allocation is None:
        return
    if allocation.user_id != instance.user_id:
        raise QuotaError('resource_allocation_owner_mismatch', '资源归属异常')
    if (quota.cpu_allocated_millicores < allocation.cpu_millicores or
        quota.memory_allocated_mib < allocation.memory_mib or
        quota.storage_allocated_gib < allocation.storage_gib):
        raise QuotaError('resource_allocation_inconsistent', '资源汇总异常')
    quota.cpu_allocated_millicores -= allocation.cpu_millicores
    quota.memory_allocated_mib -= allocation.memory_mib
    quota.storage_allocated_gib -= allocation.storage_gib
    db.delete(allocation)


def serialize_user_quota(q):
    cpu, memory, storage = q.cpu_quota_millicores, q.memory_quota_mib, q.storage_quota_gib
    used_cpu, used_memory, used_storage = q.cpu_allocated_millicores, q.memory_allocated_mib, q.storage_allocated_gib
    return {'cpu': {'quota_millicores': cpu, 'allocated_millicores': used_cpu, 'available_millicores': max(cpu - used_cpu, 0)},
            'memory': {'quota_mib': memory, 'allocated_mib': used_memory, 'available_mib': max(memory - used_memory, 0)},
            'storage': {'quota_gib': storage, 'allocated_gib': used_storage, 'available_gib': max(storage - used_storage, 0)},
            'k8s_sync_status': q.k8s_sync_status, 'quota_version': q.quota_version, 'k8s_synced_version': q.k8s_synced_version,
            'k8s_sync_error_code': getattr(q, 'k8s_sync_error_code', None),
            'over_quota': used_cpu > cpu or used_memory > memory or used_storage > storage,
            'fixed_limits': {'pods': settings.user_namespace_quota_pods, 'persistentvolumeclaims': settings.user_namespace_quota_pvcs}}


@observe_event('quota', None, success='completed')
def update_user_quota(quota, cpu, memory, storage):
    if (cpu < quota.cpu_allocated_millicores or memory < quota.memory_allocated_mib or storage < quota.storage_allocated_gib):
        raise QuotaError('resource_quota_below_allocated', '新配额不能低于当前已预留资源')
    quota.cpu_quota_millicores = cpu
    quota.memory_quota_mib = memory
    quota.storage_quota_gib = storage
    quota.quota_version += 1
    quota.k8s_sync_status = 'pending'
    quota.k8s_sync_error_code = None


def audit_resource_allocation_totals(db, quota):
    cpu, memory, storage = db.execute(select(
        func.coalesce(func.sum(InstanceResourceAllocation.cpu_millicores), 0),
        func.coalesce(func.sum(InstanceResourceAllocation.memory_mib), 0),
        func.coalesce(func.sum(InstanceResourceAllocation.storage_gib), 0),
    ).where(InstanceResourceAllocation.user_id == quota.user_id)).one()
    current = (quota.cpu_allocated_millicores, quota.memory_allocated_mib, quota.storage_allocated_gib)
    totals = (int(cpu), int(memory), int(storage))
    if current != totals:
        quota.cpu_allocated_millicores, quota.memory_allocated_mib, quota.storage_allocated_gib = totals
    return current != totals


@observe_event('quota', None, success='completed')
def sync_user_resource_quota(bind, user_id):
    # The advisory lock serializes all quota writers for a user. It is not a row lock.
    from app.models import User
    from app.services.namespace_service import make_clients, provision_resource_limits
    with quota_sync_guard(bind, user_id) as connection:
        with Session(bind=connection) as db:
            quota = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)).first()
            user = db.get(User, user_id)
            if quota is None or user is None:
                return
            snapshot = quota_snapshot(quota)
            namespace = user.namespace_name
            username = user.username
            db.commit()
            connection.commit()
            error_code = None
            if (snapshot.cpu_allocated_millicores > snapshot.cpu_quota_millicores or
                snapshot.memory_allocated_mib > snapshot.memory_quota_mib or
                snapshot.storage_allocated_gib > snapshot.storage_quota_gib):
                error_code = 'allocated_exceeds_quota'
            else:
                try:
                    if namespace != username:
                        raise ValueError('namespace mismatch')
                    core, _ = make_clients()
                    ns = core.read_namespace(namespace, _request_timeout=8)
                    if (ns.metadata.labels or {}).get('mini-paas.io/user-id') != str(user_id):
                        raise ValueError('namespace ownership conflict')
                    provision_resource_limits(core, namespace, snapshot)
                except Exception as error:
                    logger.warning('Resource quota sync failed: %s', type(error).__name__)
                    error_code = 'k8s_quota_sync_failed'
            current = lock_user_quota(db, user_id)
            if current.quota_version != snapshot.quota_version:
                current.k8s_sync_status = 'pending'
                current.k8s_sync_error_code = None
            elif error_code:
                current.k8s_sync_status = 'error'
                current.k8s_sync_error_code = error_code
            else:
                current.k8s_sync_status = 'synced'
                current.k8s_synced_version = snapshot.quota_version
                current.k8s_sync_error_code = None
            current.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
            db.commit()
            connection.commit()


@observe_event('quota', None, success='completed')
def reconcile_resource_quotas():
    from app.db.session import SessionLocal, engine
    with SessionLocal() as db:
        ids = list(db.scalars(select(UserResourceQuota.user_id)
            .where(UserResourceQuota.k8s_sync_status.in_(['pending', 'error']))
            .order_by(UserResourceQuota.updated_at, UserResourceQuota.id)
            .limit(settings.instance_reconcile_batch_size)).all())
    for user_id in ids:
        try:
            sync_user_resource_quota(engine, user_id)
        except Exception as error:
            logger.warning('Quota reconciliation failed: %s', type(error).__name__)


def audit_resource_quotas():
    from app.db.session import SessionLocal
    with SessionLocal() as db:
        ids = list(db.scalars(select(UserResourceQuota.user_id).order_by(UserResourceQuota.updated_at, UserResourceQuota.id)
                             .limit(settings.instance_reconcile_batch_size)).all())
    for user_id in ids:
        with SessionLocal() as db:
            try:
                quota = lock_user_quota(db, user_id)
                if audit_resource_allocation_totals(db, quota):
                    logger.warning('Resource allocation counters corrected for user id %s', user_id)
                    if (quota.cpu_allocated_millicores > quota.cpu_quota_millicores or
                        quota.memory_allocated_mib > quota.memory_quota_mib or
                        quota.storage_allocated_gib > quota.storage_quota_gib):
                        quota.k8s_sync_status = 'error'
                        quota.k8s_sync_error_code = 'allocated_exceeds_quota'
                quota.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
                db.commit()
            except Exception as error:
                db.rollback()
                logger.warning('Resource audit failed: %s', type(error).__name__)
