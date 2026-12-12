import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock
from app.services.resource_quota_service import reserve_instance_resources, release_instance_resources, QuotaError, serialize_user_quota


def quota(**overrides):
    values = dict(user_id=1, cpu_quota_millicores=2000, memory_quota_mib=2048, storage_quota_gib=20,
                  cpu_allocated_millicores=0, memory_allocated_mib=0, storage_allocated_gib=0,
                  k8s_sync_status='synced', quota_version=1, k8s_synced_version=1)
    return Obj(**(values | overrides))


class QuotaServiceTests(unittest.TestCase):
    def test_reservation_updates_all_dimensions(self):
        db = MagicMock(); q = quota(); instance = Obj(id=4, user_id=1)
        reserve_instance_resources(db, q, instance, 500, 768, 3)
        self.assertEqual((q.cpu_allocated_millicores, q.memory_allocated_mib, q.storage_allocated_gib), (500, 768, 3))
        self.assertEqual(db.add.call_args.args[0].instance_id, 4)

    def test_custom_reservation_keeps_exact_requested_amounts(self):
        db = MagicMock(); q = quota(); instance = Obj(id=4, user_id=1)
        reserve_instance_resources(db, q, instance, 700, 1700, 5)
        allocation = db.add.call_args.args[0]
        self.assertEqual((allocation.cpu_millicores, allocation.memory_mib, allocation.storage_gib), (700, 1700, 5))
        self.assertEqual((q.cpu_allocated_millicores, q.memory_allocated_mib, q.storage_allocated_gib), (700, 1700, 5))

    def test_lower_custom_quota_still_limits_allocation(self):
        db = MagicMock(); q = quota(memory_quota_mib=1024)
        with self.assertRaises(QuotaError):
            reserve_instance_resources(db, q, Obj(id=4, user_id=1), 700, 1700, 5)
        db.add.assert_not_called()

    def test_exceeded_quota_does_not_change_counters(self):
        db = MagicMock(); q = quota(cpu_allocated_millicores=1800)
        with self.assertRaises(QuotaError) as error:
            reserve_instance_resources(db, q, Obj(id=4, user_id=1), 500, 256, 1)
        self.assertEqual(error.exception.code, 'resource_quota_exceeded')
        self.assertEqual(q.cpu_allocated_millicores, 1800)
        db.add.assert_not_called()

    def test_pending_or_version_mismatch_rejects_reservation(self):
        for q in [quota(k8s_sync_status='pending'), quota(k8s_synced_version=0)]:
            with self.assertRaises(QuotaError):
                reserve_instance_resources(MagicMock(), q, Obj(id=4, user_id=1), 500, 256, 1)

    def test_release_is_idempotent(self):
        db = MagicMock(); db.scalars.return_value.first.return_value = None
        q = quota(cpu_allocated_millicores=500, memory_allocated_mib=768, storage_allocated_gib=3)
        release_instance_resources(db, q, Obj(id=4, user_id=1))
        self.assertEqual(q.cpu_allocated_millicores, 500)
        db.delete.assert_not_called()

    def test_release_subtracts_recorded_allocation(self):
        db = MagicMock(); q = quota(cpu_allocated_millicores=800, memory_allocated_mib=1024, storage_allocated_gib=8)
        allocation = Obj(user_id=1, cpu_millicores=500, memory_mib=768, storage_gib=3)
        db.scalars.return_value.first.return_value = allocation
        release_instance_resources(db, q, Obj(id=4, user_id=1))
        self.assertEqual((q.cpu_allocated_millicores, q.memory_allocated_mib, q.storage_allocated_gib), (300, 256, 5))
        db.delete.assert_called_once_with(allocation)

    def test_over_quota_remaining_is_never_negative(self):
        result = serialize_user_quota(quota(cpu_allocated_millicores=2500))
        self.assertTrue(result['over_quota'])
        self.assertEqual(result['cpu']['available_millicores'], 0)
