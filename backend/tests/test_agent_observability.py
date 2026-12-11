import unittest
from unittest.mock import MagicMock, patch
from langchain_core.messages import AIMessageChunk
from app.agent.observability import ObservedModel, create_trace, fetch_metrics, fetch_trace, resolve_project_id, trace_summary, _metrics_cache, _trace_cache


class ObservedModelStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_chunks_and_usage_are_recorded(self):
        async def stream(messages):
            yield AIMessageChunk(content='a')
            yield AIMessageChunk(content='b', usage_metadata={'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7})
        model, trace = MagicMock(), MagicMock()
        model.astream.side_effect = stream
        chunks = [chunk async for chunk in ObservedModel(model, trace, 'model').astream([])]
        self.assertEqual([chunk.content for chunk in chunks], ['a', 'b'])
        generation = trace.start_generation.return_value
        generation.update.assert_called_once_with(usage_details={'input': 5, 'output': 2})
        generation.end.assert_called_once()

    async def test_exception_and_cancel_close_generation(self):
        import asyncio
        for error in (RuntimeError('model failed'), asyncio.CancelledError()):
            async def stream(messages):
                yield AIMessageChunk(content='a')
                raise error
            model, trace = MagicMock(), MagicMock()
            model.astream.side_effect = stream
            with self.assertRaises(type(error)):
                _ = [chunk async for chunk in ObservedModel(model, trace, 'model').astream([])]
            trace.start_generation.return_value.end.assert_called_once()

    async def test_langfuse_failure_does_not_stop_stream(self):
        async def stream(messages):
            yield AIMessageChunk(content='answer')
        model, trace = MagicMock(), MagicMock()
        model.astream.side_effect = stream
        trace.start_generation.side_effect = RuntimeError('unavailable')
        chunks = [chunk async for chunk in ObservedModel(model, trace, 'model').astream([])]
        self.assertEqual(chunks[0].content, 'answer')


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

    @patch('app.agent.observability.fetch_trace')
    def test_trace_summary_uses_root_duration_and_generations_from_all_pages(self, fetch):
        fetch.side_effect = [
            {'status': 'available', 'items': [
                {'name': 'agent_run', 'parentObservationId': None, 'latency': 27.655, 'type': 'SPAN', 'totalCost': 50},
                {'name': 'child', 'parentObservationId': 'root', 'latency': 10, 'type': 'SPAN'},
                {'type': 'GENERATION', 'totalCost': 0.02},
            ], 'cursor': 'next'},
            {'status': 'available', 'items': [{'type': 'GENERATION', 'totalCost': 0.035417}], 'cursor': None},
        ]
        result = trace_summary('trace', 1000)
        self.assertEqual(result['duration_seconds'], 27.655)
        self.assertEqual(result['total_cost_usd'], 0.055417)
        self.assertEqual(result['generation_count'], 2)
        self.assertTrue(result['cost_available'])
        self.assertEqual(fetch.call_args_list[1].args, ('trace', 'next'))

    @patch('app.agent.observability.fetch_trace')
    def test_trace_summary_falls_back_to_run_duration_and_zero_for_no_generation(self, fetch):
        fetch.return_value = {'status': 'available', 'items': [{'type': 'SPAN', 'totalCost': 10}], 'cursor': None}
        self.assertEqual(trace_summary('trace', 4597), {'duration_seconds': 4.597, 'total_cost_usd': 0.0,
                                                        'cost_available': True, 'generation_count': 0})

    @patch('app.agent.observability.fetch_trace')
    def test_trace_summary_does_not_return_partial_or_missing_generation_cost(self, fetch):
        fetch.return_value = {'status': 'available', 'items': [
            {'type': 'GENERATION', 'totalCost': 0.5}, {'type': 'GENERATION', 'totalCost': None}], 'cursor': None}
        result = trace_summary('trace', 1000)
        self.assertIsNone(result['total_cost_usd'])
        self.assertFalse(result['cost_available'])
        self.assertEqual(result['generation_count'], 2)

    @patch('app.agent.observability.fetch_trace')
    def test_trace_summary_unavailable_or_incomplete_keeps_run_fallback(self, fetch):
        fetch.side_effect = [
            {'status': 'available', 'items': [{'type': 'GENERATION', 'totalCost': 0.5}], 'cursor': 'next'},
            {'status': 'unavailable', 'items': [], 'cursor': None},
        ]
        result = trace_summary('trace', 4597)
        self.assertEqual(result['duration_seconds'], 4.597)
        self.assertIsNone(result['total_cost_usd'])
        self.assertFalse(result['cost_available'])

    @patch('app.agent.observability.fetch_trace')
    def test_repeated_cursor_cannot_produce_a_partial_total(self, fetch):
        fetch.return_value = {'status': 'available', 'items': [{'type': 'GENERATION', 'totalCost': 1}], 'cursor': 'same'}
        result = trace_summary('trace', 1000)
        self.assertFalse(result['cost_available'])
        self.assertIsNone(result['total_cost_usd'])

    @patch('app.agent.observability.fetch_trace')
    def test_nested_or_multiple_roots_are_not_added_together(self, fetch):
        fetch.return_value = {'status': 'available', 'cursor': None, 'items': [
            {'name': 'agent_run', 'parentObservationId': 'parent', 'latency': 99},
            {'name': 'agent_run', 'parentObservationId': None, 'latency': 2},
            {'name': 'agent_run', 'parentObservationId': None, 'latency': 3},
        ]}
        self.assertEqual(trace_summary('trace', 1000)['duration_seconds'], 2)
