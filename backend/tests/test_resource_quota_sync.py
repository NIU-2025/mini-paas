import unittest
from contextlib import contextmanager
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from app.services.resource_quota_service import sync_user_resource_quota


class QuotaSyncTests(unittest.TestCase):
    def setUp(self):
        self.connection, self.db, self.core = MagicMock(), MagicMock(), MagicMock()
        self.quota = Obj(user_id=1, cpu_quota_millicores=2000, memory_quota_mib=2048, storage_quota_gib=20,
            cpu_allocated_millicores=500, memory_allocated_mib=512, storage_allocated_gib=5,
            k8s_sync_status='pending', quota_version=1, k8s_synced_version=0, k8s_sync_error_code=None)
        self.db.scalars.return_value.first.return_value = self.quota
        self.db.get.return_value = Obj(username='alice', namespace_name='alice')
        self.core.read_namespace.return_value.metadata.labels = {'mini-paas.io/user-id': '1'}
        guard = patch('app.services.resource_quota_service.quota_sync_guard')
        self.guard = guard.start(); self.addCleanup(guard.stop)
        self.guard.return_value.__enter__.return_value = self.connection
        session = patch('app.services.resource_quota_service.Session')
        self.session = session.start(); self.addCleanup(session.stop)
        self.session.return_value.__enter__.return_value = self.db
        clients = patch('app.services.namespace_service.make_clients', return_value=(self.core, MagicMock()))
        clients.start(); self.addCleanup(clients.stop)

    @patch('app.services.namespace_service.provision_resource_limits')
    def test_only_same_version_is_marked_synced(self, apply):
        def change_version(*args):
            self.db.commit.assert_called_once()  # Read transaction ends before Kubernetes call.
            self.quota.quota_version = 2
        apply.side_effect = change_version
        sync_user_resource_quota(MagicMock(), 1)
        self.assertEqual(self.quota.k8s_sync_status, 'pending')
        self.assertEqual(self.quota.k8s_synced_version, 0)

    @patch('app.services.namespace_service.provision_resource_limits')
    def test_overallocated_quota_is_never_patched(self, apply):
        self.quota.cpu_allocated_millicores = 2500
        sync_user_resource_quota(MagicMock(), 1)
        apply.assert_not_called()
        self.assertEqual(self.quota.k8s_sync_status, 'error')

    @patch('app.services.namespace_service.provision_resource_limits')
    def test_success_sets_matching_synced_version(self, apply):
        sync_user_resource_quota(MagicMock(), 1)
        self.assertEqual(self.quota.k8s_sync_status, 'synced')
        self.assertEqual(self.quota.k8s_synced_version, 1)

    @patch('app.services.namespace_service.provision_resource_limits', side_effect=RuntimeError('unavailable'))
    def test_failure_records_safe_error_and_can_retry(self, apply):
        sync_user_resource_quota(MagicMock(), 1)
        self.assertEqual(self.quota.k8s_sync_status, 'error')
        self.assertEqual(self.quota.k8s_sync_error_code, 'k8s_quota_sync_failed')
        apply.side_effect = None
        sync_user_resource_quota(MagicMock(), 1)
        self.assertEqual(self.quota.k8s_sync_status, 'synced')
        self.assertIsNone(self.quota.k8s_sync_error_code)
