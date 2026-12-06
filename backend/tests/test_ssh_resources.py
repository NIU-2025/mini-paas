import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from kubernetes.client.exceptions import ApiException

from app.services.ssh_service import allowed_cidrs, make_ssh_resources, create_ssh_resources


class SSHResourceTests(unittest.TestCase):
    def test_cidr_validation_rejects_open_internet(self):
        for value in ('', '0.0.0.0/0', '::/0', 'invalid'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                allowed_cidrs(value)
        self.assertEqual(allowed_cidrs('192.168.10.0/24'), ['192.168.10.0/24'])

    def test_resources_use_local_nodeport_and_private_secret(self):
        user = SimpleNamespace(id=1, namespace_name='alice')
        instance = SimpleNamespace(id=12, user_id=1)
        secret, policy, service = make_ssh_resources(user, instance, ['192.168.10.0/24'])
        self.assertEqual(secret.metadata.name, 'mp-12-ssh')
        self.assertEqual(service.spec.external_traffic_policy, 'Local')
        self.assertEqual(service.spec.selector['mini-paas.io/instance-id'], '12')
        self.assertEqual(policy.spec.ingress[0].ports[0].port, 22)
        self.assertGreaterEqual(len(secret.string_data['SSH_PASSWORD']), 24)
        self.assertIn('OPENSSH PRIVATE KEY', secret.string_data['ssh_host_ed25519_key'])

    def test_create_orders_policy_before_public_service(self):
        user, instance = SimpleNamespace(id=1, namespace_name='alice'), SimpleNamespace(id=12, user_id=1)
        core, network = MagicMock(), MagicMock()
        core.read_namespaced_secret.side_effect = ApiException(status=404)
        core.read_namespaced_service.side_effect = ApiException(status=404)
        network.read_namespaced_network_policy.side_effect = ApiException(status=404)
        calls = []
        network.create_namespaced_network_policy.side_effect = lambda *args, **kwargs: calls.append('policy')
        core.create_namespaced_secret.side_effect = lambda *args, **kwargs: calls.append('secret')
        core.create_namespaced_service.side_effect = lambda *args, **kwargs: calls.append('service')
        create_ssh_resources(user, instance, core, network, ['192.168.10.0/24'])
        self.assertEqual(calls, ['policy', 'secret', 'service'])

    def test_existing_foreign_policy_is_rejected(self):
        user, instance = SimpleNamespace(id=1, namespace_name='alice'), SimpleNamespace(id=12, user_id=1)
        core, network = MagicMock(), MagicMock()
        network.read_namespaced_network_policy.return_value = SimpleNamespace(metadata=SimpleNamespace(labels={}, uid='other'))
        with self.assertRaises(Exception):
            create_ssh_resources(user, instance, core, network, ['192.168.10.0/24'])
        core.create_namespaced_service.assert_not_called()
