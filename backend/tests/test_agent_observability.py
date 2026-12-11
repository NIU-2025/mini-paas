import unittest
from unittest.mock import MagicMock, patch
from app.agent.observability import create_trace, fetch_metrics, fetch_trace, resolve_project_id, _metrics_cache, _trace_cache


class ObservabilityTests(unittest.TestCase):
    def setUp(self):
        _metrics_cache.clear()
        _trace_cache.clear()

    @patch('app.agent.observability.settings.langfuse_public_key', 'public')
    @patch('app.agent.observability.settings.langfuse_secret_key', 'secret')
    @patch('app.agent.observability.Langfuse', side_effect=RuntimeError('unavailable'))
    def test_langfuse_initialization_failure_does_not_raise(self, client):
        self.assertIsNone(create_trace('run', 'conversation', 1, 'version'))

    @patch('app.agent.observability.settings.langfuse_base_url', '')
    @patch('app.agent.observability.settings.langfuse_project_id', '')
    def test_missing_project_returns_unavailable_not_zero(self):
        result = fetch_metrics(7)
        self.assertEqual(result['status'], 'unavailable')
        self.assertIsNone(result['tokens'])
        self.assertIsNone(result['cost'])

    @patch('app.agent.observability.settings.langfuse_project_id', 'project')
    @patch('app.agent.observability.settings.langfuse_secret_key', 'secret')
    @patch('app.agent.observability.settings.langfuse_base_url', 'https://langfuse.example')
    @patch('app.agent.observability.httpx.get')
    def test_metrics_cache_avoids_repeated_requests(self, get):
        response = MagicMock()
        response.json.return_value = {'data': [{'sum_totalTokens': 100, 'sum_totalCost': 0.2}]}
        get.return_value = response
        self.assertEqual(fetch_metrics(7)['tokens'], 100)
        self.assertEqual(fetch_metrics(7)['cost'], 0.2)
        self.assertEqual(get.call_count, 1)

    @patch('app.agent.observability.settings.langfuse_project_id', 'project')
    @patch('app.agent.observability.settings.langfuse_secret_key', 'secret')
    @patch('app.agent.observability.settings.langfuse_base_url', 'https://langfuse.example')
    @patch('app.agent.observability.httpx.get', side_effect=RuntimeError('down'))
    def test_outage_returns_stale_values_with_timestamp(self, get):
        _metrics_cache[7] = (-1000000, {'status': 'available', 'tokens': 100, 'cost': 0.2, 'updated_at': 'previous'})
        result = fetch_metrics(7)
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['tokens'], 100)
        self.assertEqual(result['updated_at'], 'previous')

    @patch('app.agent.observability.settings.langfuse_project_id', 'project')
    @patch('app.agent.observability.settings.langfuse_secret_key', 'secret')
    @patch('app.agent.observability.settings.langfuse_base_url', 'https://langfuse.example')
    @patch('app.agent.observability.httpx.get')
    def test_trace_does_not_return_private_input_or_output(self, get):
        response = MagicMock()
        response.json.return_value = {'data': [{'id': 'span', 'input': 'private', 'output': 'private'}], 'meta': {}}
        get.return_value = response
        self.assertEqual(fetch_trace('trace')['items'], [{'id': 'span'}])

    @patch('app.agent.observability.settings.langfuse_project_id', '')
    @patch('app.agent.observability.settings.langfuse_public_key', 'public')
    @patch('app.agent.observability.settings.langfuse_secret_key', 'secret')
    @patch('app.agent.observability.settings.langfuse_base_url', 'https://langfuse.example')
    @patch('app.agent.observability.httpx.get')
    def test_project_id_can_be_discovered_with_existing_keys(self, get):
        response = MagicMock()
        response.json.return_value = {'data': [{'id': 'project-discovered'}]}
        get.return_value = response
        self.assertEqual(resolve_project_id(), 'project-discovered')
