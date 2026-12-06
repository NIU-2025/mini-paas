import unittest
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch
from kubernetes.client.exceptions import ApiException
from app.services.namespace_service import provision_user_namespace


class NamespaceTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.user = SimpleNamespace(id=7, username='alice', namespace_name='alice', namespace_status='pending')
        self.core, self.network = Mock(), Mock()
        guard = patch('app.services.namespace_service.quota_sync_guard').start()
        session = patch('app.services.namespace_service.Session').start()
        self.binding = patch('app.services.namespace_service.provision_exec_rolebinding').start()
        self.ssh_binding = patch('app.services.namespace_service.provision_ssh_rolebinding').start()
        self.addCleanup(patch.stopall)
        guard.return_value.__enter__.return_value = MagicMock()
        work = session.return_value.__enter__.return_value
        work.scalars.return_value.first.return_value = SimpleNamespace(user_id=7, cpu_quota_millicores=2000,
            memory_quota_mib=2048, storage_quota_gib=20, cpu_allocated_millicores=0,
            memory_allocated_mib=0, storage_allocated_gib=0, k8s_sync_status='pending', quota_version=1,
            k8s_synced_version=0, k8s_sync_error_code=None)

    @patch('app.services.namespace_service.make_clients')
    def test_conflicting_namespace_fails_without_overwriting(self, clients):
        clients.return_value = (self.core, self.network)
        self.core.read_namespace.return_value.metadata.labels = {'mini-paas.io/user-id': '8'}
        self.assertFalse(provision_user_namespace(self.db, self.user))
        self.assertEqual(self.user.namespace_status, 'failed')
        self.core.patch_namespace.assert_not_called()
        self.binding.assert_not_called()

    @patch('app.services.namespace_service.make_clients')
    def test_namespace_creation_failure_preserves_user(self, clients):
        clients.return_value = (self.core, self.network)
        self.core.read_namespace.side_effect = ApiException(status=403)
        self.assertFalse(provision_user_namespace(self.db, self.user))
        self.assertEqual(self.user.namespace_status, 'failed')
        self.db.delete.assert_not_called()

    @patch('app.services.namespace_service.make_clients')
    def test_existing_owned_namespace_is_idempotent(self, clients):
        clients.return_value = (self.core, self.network)
        self.core.read_namespace.return_value.metadata.labels = {'mini-paas.io/user-id': '7'}
        self.assertTrue(provision_user_namespace(self.db, self.user))
        self.assertTrue(provision_user_namespace(self.db, self.user))
        self.assertEqual(self.user.namespace_status, 'ready')
        self.core.create_namespace.assert_not_called()

    @patch('app.services.namespace_service.make_clients')
    def test_policy_allows_only_same_namespace_ingress(self, clients):
        clients.return_value = (self.core, self.network)
        self.core.read_namespace.return_value.metadata.labels = {'mini-paas.io/user-id': '7'}
        self.assertTrue(provision_user_namespace(self.db, self.user))
        policy = self.network.patch_namespaced_network_policy.call_args.args[2]
        self.assertEqual(policy['spec']['policyTypes'], ['Ingress'])
        self.assertEqual(policy['spec']['ingress'], [{'from': [{'podSelector': {}}]}])
