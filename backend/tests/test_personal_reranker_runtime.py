import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

os.environ.setdefault('DB_PASSWORD', 'offline')
from app.knowledge.reranker_client import RerankerClient


class PersonalRerankerTests(unittest.TestCase):
    def test_uses_personal_endpoint_key_and_authorized_input(self):
        snapshot = SimpleNamespace(endpoint='https://rerank.example/v1', model_name='personal-model',
                                   api_key='personal-secret', protocol='generic')
        config = SimpleNamespace(reranker_api_url='https://global.example', reranker_model='global',
                                 reranker_api_key='global-secret', reranker_provider='generic')
        def handler(request):
            self.assertEqual(str(request.url), snapshot.endpoint)
            self.assertEqual(request.headers['authorization'], 'Bearer personal-secret')
            self.assertNotIn(b'global-secret', request.content)
            return httpx.Response(200, json={'results':[{'index':0,'relevance_score':0.8}]})
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch('app.core.model_transport.checked_sync_client', return_value=client), \
             patch('httpx.post', side_effect=AssertionError('global fallback')):
            self.assertEqual(RerankerClient(config, snapshot).rank('question', ['authorized'], 2), [0])
