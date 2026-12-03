import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from kubernetes.client.exceptions import ApiException
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app
from app.services.monitoring_service import cpu_millicores, memory_bytes, pod_resources, aggregate_namespace, node_info, get_metrics, overview, workspace


def container(cpu='0', memory='0'):
    return Obj(resources=Obj(requests={'cpu': cpu, 'memory': memory}, limits={}), restart_policy=None)


def pod(name, phase='Running', init=None, overhead=None):
    return Obj(metadata=Obj(name=name, namespace='alice', creation_timestamp=None),
        spec=Obj(containers=[container('100m', '128Mi'), container('200m', '128Mi')],
                 init_containers=init or [], overhead=overhead, node_name='node1', resources=None),
        status=Obj(phase=phase, container_statuses=[]))


class MonitoringTests(unittest.TestCase):
    def test_quantities(self):
        self.assertEqual([cpu_millicores(x) for x in ('100m', '500m', '1')], [100, 500, 1000])
        self.assertEqual(cpu_millicores('500000000n'), 500)
        self.assertEqual([memory_bytes(x) for x in ('128Mi', '1Gi', '512Ki')], [134217728, 1073741824, 524288])
        self.assertIsNone(cpu_millicores(None))

    def test_init_max_and_overhead(self):
        result = pod_resources(pod('a', init=[container('400m', '64Mi'), container('200m', '512Mi')],
                                   overhead={'cpu': '50m', 'memory': '1Mi'}))
        self.assertEqual(result['cpu_requests_millicores'], 450)
        self.assertEqual(result['memory_requests_bytes'], 513 * 1024 * 1024)

    def test_missing_running_metrics_is_not_zero(self):
        result = aggregate_namespace('alice', [pod('a'), pod('b', 'Pending')], {}, True)
        self.assertFalse(result['metrics_complete'])
        self.assertIsNone(result['cpu_usage_millicores'])
        self.assertEqual(result['cpu_requests_millicores'], 600)

    def test_no_running_pods_usage_zero(self):
        result = aggregate_namespace('alice', [pod('a', 'Pending')], {}, True)
        self.assertEqual(result['cpu_usage_millicores'], 0)

    def test_node_capacity_allocatable_and_terminal_pods(self):
        node = Obj(metadata=Obj(name='node1'), spec=Obj(unschedulable=False),
                   status=Obj(capacity={'cpu': '2', 'memory': '2Gi'}, allocatable={'cpu': '1', 'memory': '1Gi'},
                              addresses=[], conditions=[Obj(type='Ready', status='True')]))
        result = node_info(node, [pod('a'), pod('b', 'Succeeded')], {}, {})
        self.assertEqual(result['cpu_capacity_millicores'], 2000)
        self.assertEqual(result['cpu_allocatable_millicores'], 1000)
        self.assertEqual(result['cpu_requests_millicores'], 300)
        self.assertEqual(result['cpu_requests_percent'], 30)
        self.assertIsNone(result['cpu_usage_percent'])

    def test_metrics_failure_is_partial(self):
        custom = Obj(list_cluster_custom_object=lambda **kwargs: (_ for _ in ()).throw(ApiException(status=503)))
        self.assertEqual(get_metrics(custom, 'nodes'), ([], False))

    def test_pod_metric_sums_containers(self):
        metrics = {('alice', 'a'): {'containers': [{'usage': {'cpu': '100m', 'memory': '1Mi'}},
                                                    {'usage': {'cpu': '200m', 'memory': '2Mi'}}]}}
        result = aggregate_namespace('alice', [pod('a')], metrics, True)
        self.assertEqual(result['cpu_usage_millicores'], 300)
        self.assertEqual(result['memory_usage_bytes'], 3 * 1024 * 1024)

    def test_partial_container_metrics_are_not_complete(self):
        item = pod('a')
        item.spec.containers[0].name = 'one'
        item.spec.containers[1].name = 'two'
        metrics = {('alice', 'a'): {'containers': [{'name': 'one', 'usage': {'cpu': '100m', 'memory': '1Mi'}}]}}
        result = aggregate_namespace('alice', [item], metrics, True)
        self.assertFalse(result['metrics_complete'])
        self.assertIsNone(result['cpu_usage_millicores'])

    @patch('app.services.monitoring_service.clients')
    def test_overview_keeps_core_data_when_metrics_unavailable(self, clients):
        core, metrics = MagicMock(), MagicMock()
        clients.return_value = core, metrics
        core.list_node.return_value.items = [Obj(metadata=Obj(name='node1'), spec=Obj(unschedulable=False),
            status=Obj(capacity={'cpu': '2', 'memory': '2Gi'}, allocatable={'cpu': '1', 'memory': '1Gi'}, addresses=[], conditions=[]))]
        core.list_pod_for_all_namespaces.return_value.items = [pod('a')]
        core.list_namespace.return_value.items = [Obj(metadata=Obj(name='alice'))]
        metrics.list_cluster_custom_object.side_effect = ApiException(status=503)
        user = Obj(id=1, username='alice', namespace_name='alice', namespace_status='ready')
        result = overview([user])
        self.assertFalse(result['metrics_available'])
        self.assertEqual(result['cluster']['cpu_requests_millicores'], 300)
        self.assertIsNone(result['cluster']['cpu_usage_millicores'])
        self.assertIsNone(result['namespaces'][0]['cpu_usage_millicores'])

    @patch('app.services.monitoring_service.clients')
    def test_missing_workspace_never_reads_another_namespace(self, clients):
        core, metrics = MagicMock(), MagicMock()
        clients.return_value = core, metrics
        core.read_namespace.side_effect = ApiException(status=404)
        result = workspace(Obj(username='alice', namespace_name='alice', namespace_status='pending'))
        self.assertFalse(result['namespace_exists'])
        core.list_namespaced_pod.assert_not_called()


class MonitoringApiTests(unittest.TestCase):
    def setUp(self):
        self.user = Obj(username='alice', namespace_name='alice', namespace_status='ready', roles=[Obj(role_code='user')])
        app.dependency_overrides[authenticated_user] = lambda: self.user
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def test_user_cannot_access_admin_or_select_namespace(self):
        self.assertEqual(self.client.get('/admin/monitoring/overview').status_code, 403)
        with patch('app.api.monitoring.monitoring.workspace', return_value={'namespace_name': 'alice'}) as query:
            response = self.client.get('/monitoring/workspace?namespace=bob')
        self.assertEqual(response.json()['namespace_name'], 'alice')
        self.assertEqual(query.call_args.args, (self.user,))

    def test_core_failure_returns_503(self):
        with patch('app.api.monitoring.monitoring.workspace', side_effect=ApiException(status=503)):
            self.assertEqual(self.client.get('/monitoring/workspace').status_code, 503)

    def test_admin_gets_overview(self):
        self.user.roles = [Obj(role_code='admin')]
        db = Obj(scalars=lambda statement: Obj(all=lambda: [self.user]))
        app.dependency_overrides[get_db] = lambda: db
        with patch('app.api.monitoring.monitoring.overview', return_value={'cluster': {'node_count': 3}}):
            response = self.client.get('/admin/monitoring/overview')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['cluster']['node_count'], 3)
