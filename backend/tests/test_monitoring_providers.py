import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from app.services.monitoring import kubernetes_provider as kube
from app.services.monitoring.log_sanitizer import redact
from app.services import monitoring_service as service


class ProviderTests(unittest.TestCase):
    def test_bad_container_never_reaches_logs(self):
        core = MagicMock()
        pod = Obj(spec=Obj(containers=[Obj(name='workload')]))
        with self.assertRaises(ValueError):
            kube.logs(core, pod, 'other', 10)
        core.read_namespaced_pod_log.assert_not_called()
        for token in ['password=abc', 'Cookie: sid=abc; next=123', 'Authorization: Bearer abc',
                      'https://user:abc@example.org', '{"api_key": "abc"}']:
            self.assertNotIn('abc', redact(token))

    def test_component_namespace_boundaries(self):
        obj = Obj(metadata=Obj(namespace='calico-system', name='calico-node-123', labels={}, owner_references=[]))
        self.assertEqual(kube.component_name(obj), 'Calico')
        with self.assertRaises(PermissionError):
            service.admin_pod('calico-system', obj.metadata.name, 'logs', component=True)

    @patch.object(service, 'clients')
    def test_component_logs_cannot_escape_via_general_route(self, clients):
        core = MagicMock()
        clients.return_value = core, None
        core.read_namespaced_pod.return_value = Obj(metadata=Obj(
            namespace='calico-system', name='calico-node-123', labels={}, owner_references=[]))
        with self.assertRaises(PermissionError):
            service.admin_pod('calico-system', 'calico-node-123', 'logs')
        core.read_namespaced_pod_log.assert_not_called()

    @patch.object(service, 'clients')
    def test_owner_checked_before_logs(self, clients):
        core = MagicMock()
        clients.return_value = core, None
        core.read_namespaced_pod.return_value = Obj(metadata=Obj(namespace='alice', uid='123',
            labels={'mini-paas.io/instance-id': '1'}))
        db = MagicMock()
        db.get.return_value = Obj(id=1, user_id=2)
        with self.assertRaises(PermissionError):
            service.workspace_pod(db, Obj(id=1, namespace_name='alice'), 'mp-1', 'logs')
        core.read_namespaced_pod_log.assert_not_called()

    @patch.object(service.prom, 'history')
    def test_empty_workspace_skips_prometheus(self, history):
        db = MagicMock()
        db.scalars.return_value.all.return_value = []
        result = service.workspace_history(db, Obj(id=1, namespace_name='alice'), '1h')
        self.assertEqual(result['status'], 'no_data')
        self.assertIsNone(result['data'])
        self.assertEqual(result['point_count'], 0)
        history.assert_not_called()

    @patch.object(service.prom, 'targets', side_effect=TimeoutError)
    def test_prometheus_failure_not_zero(self, targets):
        result = service.targets_health()
        self.assertEqual(result['status'], 'unavailable')
        self.assertIsNone(result['data'])
