import base64
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


class SSHApiTests(unittest.TestCase):
    def setUp(self):
        self.user = Obj(id=1, namespace_name='alice')
        self.instance = Obj(id=12, user_id=1, ssh_enabled=True, creation_status='created', desired_state='running', operation_status='idle')
        self.db = MagicMock()
        self.db.scalars.return_value.first.return_value = self.instance
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def test_other_users_instance_is_not_found(self):
        self.db.scalars.return_value.first.return_value = None
        self.assertEqual(self.client.get('/instances/12/ssh').status_code, 404)

    def test_stopped_instance_never_returns_password(self):
        self.instance.desired_state = 'stopped'
        response = self.client.get('/instances/12/ssh')
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('password', response.json())

    @patch('app.api.instances.client.NetworkingV1Api')
    @patch('app.api.instances.instance_pods')
    @patch('app.api.instances.make_instance_clients')
    def test_returns_current_node_and_secret_without_cache(self, clients, pods, network):
        labels = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
                  'mini-paas.io/user-id': '1', 'mini-paas.io/instance-id': '12'}
        meta = Obj(labels=labels, uid='uid', deletion_timestamp=None)
        pod = Obj(metadata=meta, status=Obj(phase='Running', conditions=[Obj(type='Ready', status='True')]), spec=Obj(node_name='node-a'))
        service = Obj(metadata=meta, spec=Obj(type='NodePort', external_traffic_policy='Local', selector=labels,
                        ports=[Obj(name='ssh', port=22, node_port=31234)]))
        secret = Obj(metadata=meta, data={'SSH_PASSWORD': base64.b64encode(b'example-password').decode()})
        network.return_value.read_namespaced_network_policy.return_value = Obj(metadata=meta)
        core = MagicMock()
        core.read_namespaced_service.return_value = service
        core.read_namespaced_secret.return_value = secret
        core.read_node.return_value = Obj(status=Obj(addresses=[Obj(type='InternalIP', address='192.168.1.7')]))
        clients.return_value = core, MagicMock()
        pods.return_value = [pod]
        response = self.client.get('/instances/12/ssh')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.json()['host'], '192.168.1.7')
        self.assertEqual(response.json()['password'], 'example-password')
        self.assertEqual(response.json()['port'], 31234)
