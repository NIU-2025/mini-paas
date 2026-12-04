"""Opt-in test against a dedicated, migrated MySQL 8 database ending in _test."""
import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.models import ContainerImage, Instance, InstanceResourceAllocation, User, UserResourceQuota
from app.services.resource_quota_service import QuotaError, lock_user_quota, reserve_instance_resources


@unittest.skipUnless(os.environ.get('MINI_PAAS_PHASE6_TEST_DATABASE_URL'), 'requires a dedicated MySQL 8 test database')
class Phase6ConcurrencyTests(unittest.TestCase):
    def test_concurrent_reservations_do_not_oversell(self):
        url = make_url(os.environ['MINI_PAAS_PHASE6_TEST_DATABASE_URL'])
        if url.get_backend_name() != 'mysql' or not (url.database or '').endswith('_test'):
            self.fail('Use a dedicated MySQL database whose name ends with _test')
        engine = create_engine(url)
        token = secrets.token_hex(8)
        username = 'quota-test-' + token
        user_id = image_id = None
        try:
            with engine.begin() as connection:
                version = connection.scalar(text('SELECT VERSION()'))
                if not version.startswith('8.') or 'mariadb' in version.lower():
                    self.fail('MySQL 8 is required')
                tables = connection.execute(text("SELECT TABLE_NAME, ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ('user_resource_quotas', 'instance_resource_allocations', 'instances')")).all()
                self.assertEqual(len(tables), 3)
                self.assertTrue(all(row.ENGINE == 'InnoDB' for row in tables))
            with Session(engine) as db:
                user = User(username=username, email=f'{username}@example.com', password_hash='test', namespace_name=username)
                image = ContainerImage(display_name=username, image_ref=f'test.invalid/{username}:latest')
                db.add_all([user, image]); db.flush()
                user_id, image_id = user.id, image.id
                db.add(UserResourceQuota(user_id=user_id, cpu_quota_millicores=1000, memory_quota_mib=1024,
                    storage_quota_gib=10, k8s_sync_status='synced', quota_version=1, k8s_synced_version=1))
                db.commit()
            barrier = Barrier(3)
            def reserve(index):
                with Session(engine) as db:
                    barrier.wait(timeout=10)
                    try:
                        quota = lock_user_quota(db, user_id)
                        instance = Instance(user_id=user_id, image_id=image_id, name=f'test-{index}', image_ref='test',
                            cpu_millicores=600, memory_mib=256, storage_gib=1,
                            deployment_name=f'{username}-{index}', pvc_name=f'{username}-{index}-pvc')
                        db.add(instance); db.flush()
                        reserve_instance_resources(db, quota, instance, 600, 256, 1)
                        db.commit()
                        return 'success'
                    except QuotaError as error:
                        db.rollback()
                        return error.code
            with ThreadPoolExecutor(max_workers=3) as executor:
                outcomes = list(executor.map(reserve, range(3)))
            self.assertEqual(outcomes.count('success'), 1)
            self.assertEqual(outcomes.count('resource_quota_exceeded'), 2)
            with Session(engine) as db:
                quota = lock_user_quota(db, user_id)
                self.assertEqual(quota.cpu_allocated_millicores, 600)
                self.assertEqual(db.scalar(select(func.count()).select_from(InstanceResourceAllocation).where(InstanceResourceAllocation.user_id == user_id)), 1)
                self.assertEqual(db.scalar(select(func.count()).select_from(Instance).where(Instance.user_id == user_id)), 1)
        finally:
            if user_id is not None:
                with engine.begin() as connection:
                    connection.execute(delete(InstanceResourceAllocation).where(InstanceResourceAllocation.user_id == user_id))
                    connection.execute(delete(Instance).where(Instance.user_id == user_id))
                    connection.execute(delete(UserResourceQuota).where(UserResourceQuota.user_id == user_id))
                    connection.execute(delete(User).where(User.id == user_id, User.username == username))
                    connection.execute(delete(ContainerImage).where(ContainerImage.id == image_id, ContainerImage.display_name == username))
            engine.dispose()
