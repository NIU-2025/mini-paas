import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

os.environ.setdefault('DB_PASSWORD', 'offline')
from app.services.model_connection_test import test_connection, ConnectionTestError


class ConnectionTests(unittest.TestCase):
    def snapshot(self, kind='llm'):
        return SimpleNamespace(kind=kind, protocol='openai_chat' if kind == 'llm' else 'generic',
            endpoint='https://example.com/v1', model_name='test-model', api_key='test-secret')

    def call_with(self, handler, kind='llm'):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch('app.services.model_connection_test.checked_sync_client', return_value=client):
            return test_connection(self.snapshot(kind))

    def test_tool_capability_and_reranker_protocol(self):
        def llm(request):
            self.assertEqual(str(request.url), 'https://example.com/v1/chat/completions')
            return httpx.Response(200, json={'choices':[{'message':{'tool_calls':[{'type':'function',
                'function':{'name':'connection_test'}}]}}]})
        self.assertTrue(self.call_with(llm)['tool_call_supported'])
        self.assertEqual(self.call_with(lambda _: httpx.Response(200, json={'results':[{'index':0,
            'relevance_score':0.5}]}), 'reranker'), {'status':'ok'})

    def test_errors_do_not_return_provider_content_or_secret(self):
        for response in (httpx.Response(401, text='test-secret'),
                         httpx.Response(200, json={'choices':[{'message':{'content':'test-secret'}}]})):
            with self.assertRaises(ConnectionTestError) as error:
                self.call_with(lambda _: response)
            self.assertNotIn('test-secret', str(error.exception))
