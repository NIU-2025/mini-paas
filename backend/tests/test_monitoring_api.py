import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


class MonitoringRoutes(unittest.TestCase):
    def setUp(self):
        self.user = Obj(id=1, namespace_name='alice', roles=[Obj(role_code='user')])
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: MagicMock()
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    @patch('app.api.monitoring.monitoring.workspace_pod', return_value={'status': 'available'})
    def test_scoped_parameters(self, query):
        root = '/monitoring/workspace/pods/mp-1/'
        for path in ['events?namespace=bob', 'logs?tail_lines=501', 'metrics?range=30d', 'metrics?query=up']:
            self.assertEqual(self.client.get(root + path).status_code, 422)
        query.assert_not_called()
        self.assertEqual(self.client.get(root + 'metrics?range=6h').status_code, 200)
        self.assertEqual(query.call_args.kwargs['time_range'], '6h')
        query.side_effect = PermissionError()
        self.assertEqual(self.client.get(root + 'events').status_code, 403)

    def test_admin_only(self):
        for path in ['cluster/metrics', 'nodes/node-1/events', 'components', 'prometheus/targets',
                     'components/coredns/logs', 'pods/bob/pod-1/logs']:
            self.assertEqual(self.client.get('/admin/monitoring/' + path).status_code, 403)
