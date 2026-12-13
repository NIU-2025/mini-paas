import unittest
from unittest.mock import patch
from app.services.monitoring import prometheus_provider as prom, promql_catalog as catalog


class PrometheusTests(unittest.TestCase):
    def setUp(self):
        prom._cache.clear()
        self.addCleanup(prom._cache.clear)

    def test_fixed_labels_and_limits(self):
        with self.assertRaises(ValueError):
            catalog.node_queries('node"} or up')
        with self.assertRaises(ValueError):
            catalog.window('30d')
        for key in catalog.RANGES:
            period, step = catalog.window(key)
            self.assertLessEqual(period // step + 1, 600)
        queries = catalog.node_queries('k8s-worker1')
        self.assertIn('nodename="k8s-worker1"', queries['cpu'][1])
        self.assertIn('mountpoint="/"', queries['disk'][1])
        pods = catalog.workload_queries('niu1', deployments=['mp-7'])
        self.assertIn('namespace="niu1"', pods['cpu'][1])
        self.assertIn('cpu="total"', pods['cpu'][1])
        self.assertNotIn('cpu="total"', pods['memory'][1])

    @patch.object(prom, '_range')
    def test_empty_matrix_is_not_a_prometheus_failure(self, query):
        query.return_value = ({}, False)
        result = prom.history({'cpu': ('m', 'cpu')}, '1h', {'type': 'workspace'})
        self.assertEqual(result['status'], 'no_data')
        self.assertEqual(result['point_count'], 0)
        self.assertEqual(result['data']['series']['cpu']['status'], 'no_data')
        self.assertIn('暂无实例资源使用记录', result['warnings'][0])

    @patch.object(prom, '_range', side_effect=TimeoutError)
    def test_failed_query_is_not_empty_data(self, query):
        result = prom.history({'cpu': ('%', 'cpu')}, '1h', {'type': 'cluster'})
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['data']['series']['cpu']['status'], 'unavailable')
        self.assertIn('查询失败', result['warnings'][0])

    @patch.object(prom, '_range')
    def test_empty_series_does_not_hide_another_query_failure(self, query):
        query.side_effect = [({}, False), TimeoutError()]
        result = prom.history({'cpu': ('m', 'cpu'), 'memory': ('MiB', 'memory')}, '1h', {})
        self.assertEqual(result['point_count'], 0)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('查询失败', result['warnings'][0])

    @patch.object(prom, '_range')
    def test_real_zeroes_are_samples(self, query):
        query.side_effect = lambda expr, start, end, step: (dict.fromkeys(range(start, end + 1, step), 0), False)
        result = prom.history({'cpu': ('m', 'cpu')}, '1h', {})
        self.assertEqual(result['status'], 'available')
        self.assertEqual(result['point_count'], 61)

    @patch.object(prom, '_range')
    def test_missing_points_and_independent_failures(self, query):
        def sample(expr, start, end, step):
            if expr == 'fail':
                raise TimeoutError()
            return {start: 0, end: 5}, False
        query.side_effect = sample
        result = prom.history({'cpu': ('m', 'ok'), 'memory': ('MiB', 'fail')}, '1h', {})
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['data']['series']['cpu']['values'][:2], [0, None])
        self.assertEqual(result['data']['series']['memory']['status'], 'unavailable')
        self.assertEqual(len(result['data']['timestamps']), 61)
        self.assertIsNone(prom.number('NaN'))

    @patch.object(prom.httpx, 'get')
    def test_targets_cache_redaction_and_errors(self, get):
        get.return_value.json.return_value = {'status': 'success', 'data': {'activeTargets': [
            {'labels': {'job': 'test', 'instance': 'node'}, 'health': 'down', 'lastError': 'token=abc'}]}}
        result = prom.targets()[0]
        self.assertEqual(result['down'], 1)
        self.assertNotIn('abc', str(result))
        prom.targets()
        get.assert_called_once()
        get.return_value.json.return_value = {'status': 'error'}
        with self.assertRaises(ValueError):
            prom.disk_usage()
