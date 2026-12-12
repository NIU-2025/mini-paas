import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


class LifecycleApiTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.user = Obj(id=1, username='alice', namespace_name='alice', namespace_status='ready')
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def test_cross_user_requests_return_404(self):
        self.db.scalars.return_value.first.return_value = None
        for method, path in [('post', '/instances/42/start'), ('delete', '/instances/42'), ('get', '/instances/42/logs')]:
            self.assertEqual(getattr(self.client, method)(path).status_code, 404)

    def test_delete_records_intent_and_is_idempotent(self):
        item = Obj(id=1, name='demo', creation_status='created', operation_status='idle', desired_state='running', cleanup_action=None,
                   operation_started_at=None, operation_error_code=None)
        self.db.scalars.return_value.first.return_value = item
        self.assertEqual(self.client.delete('/instances/1').status_code, 202)
        self.assertEqual((item.operation_status, item.cleanup_action), ('deleting', 'user_delete'))
        self.assertEqual(self.client.delete('/instances/1').status_code, 202)
        self.db.commit.assert_called_once()

    def test_recreate_rejects_namespace_parameter(self):
        response = self.client.post('/instances/1/recreate', json={'image_id': 1, 'cpu_millicores': 500,
            'memory_mib': 512, 'storage_gib': 5, 'namespace': 'bob'})
        self.assertEqual(response.status_code, 422)

    def test_duplicate_restart_is_conflict(self):
        self.db.scalars.return_value.first.return_value = Obj(creation_status='created', operation_status='restarting', desired_state='running')
        self.assertEqual(self.client.post('/instances/1/restart').status_code, 409)

    def test_log_tail_limit_is_enforced(self):
        self.assertEqual(self.client.get('/instances/1/logs?tail_lines=0').status_code, 422)

    @patch('app.services.instance_application_service.scale_instance')
    @patch('app.services.instance_application_service.make_instance_clients')
    def test_stop_records_intent_before_scale(self, clients, scale):
        item = Obj(id=1, user_id=1, name='demo', deployment_name='mp-1', creation_status='created', operation_status='idle',
                   desired_state='running', operation_started_at=None, operation_error_code=None)
        self.db.scalars.return_value.first.return_value = item
        core, apps = MagicMock(), MagicMock()
        apps.read_namespaced_deployment.return_value = Obj(metadata=Obj(uid='uid', labels={
            'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
            'mini-paas.io/user-id': '1', 'mini-paas.io/instance-id': '1'}), spec=Obj(replicas=1))
        clients.return_value = core, apps
        def check_committed(*args):
            self.db.commit.assert_called_once()
            self.assertEqual(item.operation_status, 'stopping')
        scale.side_effect = check_committed
        self.assertEqual(self.client.post('/instances/1/stop').status_code, 202)
        self.assertEqual(item.desired_state, 'stopped')
        self.assertEqual(scale.call_args.args[-1], 0)

    @patch('app.api.instances.make_instance_clients')
    def test_logs_only_read_user_workload(self, clients):
        item = Obj(id=1, user_id=1)
        self.db.scalars.return_value.first.return_value = item
        core, apps = MagicMock(), MagicMock()
        pod = Obj(metadata=Obj(name='pod', uid='pod-uid', creation_timestamp=None, labels={
            'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
            'mini-paas.io/user-id': '1', 'mini-paas.io/instance-id': '1'}))
        core.list_namespaced_pod.return_value.items = [pod]
        core.read_namespaced_pod_log.return_value = 'log'
        clients.return_value = core, apps
        response = self.client.get('/instances/1/logs?tail_lines=100')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['logs'], 'log')
        self.assertEqual(core.read_namespaced_pod_log.call_args.args, ('pod', 'alice'))
        self.assertEqual(core.read_namespaced_pod_log.call_args.kwargs['container'], 'workload')
