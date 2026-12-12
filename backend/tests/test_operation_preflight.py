import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.operation_preflight import check_operation, PreflightError
from app.core.config import settings


class OperationPreflightTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=1, username='alice', namespace_name='alice', namespace_status='ready', status='active')
        self.db = MagicMock()

    @patch('app.services.operation_preflight.make_instance_clients')
    def test_foreign_instance_is_rejected_before_kubernetes(self, clients):
        self.db.scalars.return_value.first.return_value = None
        with self.assertRaises(PreflightError) as result:
            check_operation(self.db, self.user, 'delete', {'instance_id': 7})
        self.assertEqual(result.exception.code, 'NOT_FOUND')
        clients.assert_not_called()

    @patch('app.services.operation_preflight.make_instance_clients')
    @patch('app.services.operation_preflight.get_user_quota_snapshot')
    def test_insufficient_cpu_does_not_call_kubernetes_or_reserve(self, snapshot, clients):
        prefix = settings.registry_image_prefix.rstrip('/') + '/' + settings.registry_repository_prefix.strip('/') + '/'
        image = SimpleNamespace(id=1, is_active=True, image_ref=prefix + 'ubuntu:1',
            ssh_supported=True)
        self.db.get.return_value = image
        self.db.scalar.side_effect = [None, 0]
        snapshot.return_value = SimpleNamespace(k8s_sync_status='synced', quota_version=1, k8s_synced_version=1,
            cpu_quota_millicores=500, cpu_allocated_millicores=500, memory_quota_mib=1024,
            memory_allocated_mib=0, storage_quota_gib=10, storage_allocated_gib=0)
        with self.assertRaises(PreflightError) as result:
            check_operation(self.db, self.user, 'create', {'name': 'demo', 'image_id': 1,
                'cpu_millicores': 500, 'memory_mib': 512, 'storage_gib': 5, 'ssh_enabled': False})
        self.assertEqual(result.exception.code, 'RESOURCE_QUOTA_INSUFFICIENT')
        clients.assert_not_called()
        self.db.add.assert_not_called()

