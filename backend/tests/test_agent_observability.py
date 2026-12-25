import unittest
from unittest.mock import MagicMock, patch
from langchain_core.messages import AIMessageChunk
from app.agent.observability import ObservedModel, create_trace
from app.agent import accounting, remote_trace
import httpx


class ObservedModelStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_http_attempt_for_repeated_stream_usage_through_proxy(self):
        import json
        from types import SimpleNamespace
        from app.agent.observability import ChatOpenAI
        from langchain_core.messages import HumanMessage

        async def respond(request):
            trace = request.extensions['trace']
            for method in (b'CONNECT', b'POST'):
                await trace('http11.send_request_headers.started', {'request': SimpleNamespace(method=method)})
                await trace('http11.send_request_headers.complete', {})
            chunks = [{'choices':[{'index':0,'delta':{'role':'assistant','content':'answer'},'finish_reason':'stop'}]}]
            chunks.extend({'choices':[], 'usage':{'total_tokens': n}} for n in (3, 9, 9))
            content = ''.join('data: ' + json.dumps(dict(part, id='completion', model='demo',
                              object='chat.completion.chunk', created=1)) + '\n\n' for part in chunks)
            return httpx.Response(200, headers={'content-type':'text/event-stream','x-request-id':'provider-1'},
                                  content=content + 'data: [DONE]\n\n')

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond),
                event_hooks={'request':[accounting.on_request], 'response':[accounting.on_response]}) as client:
            model = ChatOpenAI(model='demo', api_key='offline', base_url='https://offline.example/v1',
                               http_async_client=client, max_retries=0, stream_usage=True)
            with accounting.run_scope('run', 1), patch.object(accounting,'persist'), \
                    patch.object(accounting.Request, 'close', autospec=True) as close:
                chunks = [c async for c in ObservedModel(model, None, 'demo').astream([HumanMessage(content='hi')])]
                self.assertEqual(''.join(c.content for c in chunks), 'answer')
                close.assert_called_once()
                call = close.call_args.args[0]
                self.assertEqual((call.attempt, call.request_id, call.step.stage), (1, 'provider-1', 'final_answer'))
                self.assertEqual(call.fields['total_tokens'], 9)
                self.assertIsNone(call.fields['input_tokens'])
                self.assertIsNone(call.fields['output_tokens'])

    async def test_chunks_and_usage_are_recorded(self):
        async def stream(messages):
            yield AIMessageChunk(content='a')
            yield AIMessageChunk(content='b', usage_metadata={'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7})
        model, trace = MagicMock(), MagicMock()
        model.astream.side_effect = stream
        chunks = [chunk async for chunk in ObservedModel(model, trace, 'model').astream([])]
        self.assertEqual([chunk.content for chunk in chunks], ['a', 'b'])
        generation = trace.start_generation.return_value
        generation.update.assert_any_call(usage_details={'input': 5, 'output': 2})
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
        remote_trace._cache.clear()

    @patch('app.agent.observability.settings.langfuse_public_key', 'public')
    @patch('app.agent.observability.settings.langfuse_secret_key', 'secret')
    @patch('app.agent.observability.Langfuse', side_effect=RuntimeError('unavailable'))
    def test_langfuse_initialization_failure_does_not_raise(self, client):
        self.assertIsNone(create_trace('run', 'conversation', 1, 'version'))


    def test_nullable_usage(self):
        for n in (-1, 1.5, True, '0', 2**64):
            self.assertIsNone(accounting.usage_fields({'total_tokens': n})['total_tokens'])
        self.assertEqual(accounting.usage_fields({'input_tokens':0, 'output_tokens':0, 'total_tokens':0})['usage_completeness'], 'complete')
        self.assertEqual(accounting.usage_fields({'input_tokens':1, 'output_tokens':2, 'total_tokens':4})['usage_completeness'], 'partial')
        self.assertIsNone(accounting.usage_fields({'search_units':3},'reranker')['total_tokens'])


class RemoteTests(unittest.IsolatedAsyncioTestCase):
    async def test_pagination_filter_and_stale(self):
        async def get(url, **kwargs):
            if url == 'projects':
                data = {'data':[{'id':'p'}]}
            elif 'cursor' in kwargs['params']:
                data = {'data':[{'id':'second', 'traceId':'trace'}]}
            else:
                data = {'data':[{'id':'first','input':'private','metadata':{'secret':'secret'}}], 'meta':{'cursor':'page2'}}
            return httpx.Response(200, json=data, request=httpx.Request('GET', 'https://example.org'))
        with patch.multiple(remote_trace.settings, langfuse_project_id='', langfuse_base_url='https://example.org',
                langfuse_public_key='public', langfuse_secret_key='secret', langfuse_trace_cache_ttl_seconds=0), \
                patch.object(httpx.AsyncClient,'get',side_effect=get) as send:
            result = await remote_trace.fetch_trace('trace')
            self.assertEqual(result['items'], [{'id':'first'},{'id':'second'}])
            self.assertEqual(send.await_count,3)
            send.side_effect = httpx.ReadTimeout('private')
            cached = await remote_trace.fetch_trace('trace')
            self.assertEqual(cached['status'],'stale')
            self.assertEqual(cached['last_updated'], result['last_updated'])
