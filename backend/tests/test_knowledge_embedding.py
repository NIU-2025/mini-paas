import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import httpx

from app.knowledge.embedding_client import EmbeddingClient
from app.knowledge.errors import IngestionError


class Embeddings(unittest.TestCase):
    def setUp(self):
        self.config = SimpleNamespace(embedding_model='Qwen/Qwen3-VL-Embedding-8B', embedding_dimensions=4096,
                                      embedding_api_key='secret-key', embedding_api_base_url='https://mock/v1')
        self.post = Mock()
        self.client = EmbeddingClient(self.config, self.post)

    def test_default_dimension_and_index_order(self):
        rows = [{'index': i, 'embedding': [float(i)] * 4096} for i in (1, 0)]
        self.post.return_value = httpx.Response(200, json={'data': rows})
        vectors = self.client.embed(['a', 'b'])
        self.assertEqual(self.post.call_args.kwargs['json'], {'model': self.config.embedding_model, 'input': ['a', 'b']})
        self.assertEqual(vectors, [rows[1]['embedding'], rows[0]['embedding']])
        self.config.embedding_model = 'another-model'
        self.client.embed(['a', 'b'])
        self.assertEqual(self.post.call_args.kwargs['json']['dimensions'], 4096)

    def test_response_errors(self):
        self.config.embedding_dimensions = 2
        for body, code in [
            ({}, 'embedding_missing_data'),
            ({'data': None}, 'embedding_data_format'),
            ({'data': []}, 'embedding_count'),
            ({'data': [{}]}, 'embedding_index'),
            ({'data': [{'index': False}]}, 'embedding_index'),
            ({'data': [{'index': 1}]}, 'embedding_index'),
            ({'data': [{'index': 0, 'embedding': [1, 2]}] * 2}, 'embedding_index'),
            ({'data': [{'index': 0}]}, 'embedding_format'),
            ({'data': [{'index': 0, 'embedding': '12'}]}, 'embedding_format'),
            ({'data': [{'index': 0, 'embedding': [True, 2]}]}, 'embedding_format'),
            ({'data': [{'index': 0, 'embedding': [1, '2']}]}, 'embedding_format'),
        ]:
            with self.subTest(body=body), self.assertRaises(IngestionError) as error:
                self.post.return_value = httpx.Response(200, json=body)
                self.client.embed(['a', 'b'] if len(body.get('data') or []) == 2 else ['a'])
            self.assertEqual(error.exception.code, code)

    def test_safe_diagnostic_and_no_dimension_fallback(self):
        self.post.return_value = httpx.Response(200, headers={'x-siliconcloud-trace-id': 'test-id'},
                                                json={'data': [{'index': 0, 'embedding': [0.123456]}]})
        with self.assertLogs('app.knowledge.embedding_client') as logs, self.assertRaises(IngestionError) as error:
            self.client.embed(['private-content'])
        self.assertEqual(error.exception.code, 'embedding_dimension')
        message = logs.output[0]
        for field in ('http_status=200', 'test-id', 'requested=1', 'returned=1', 'dimensions=[1]'):
            self.assertIn(field, message)
        for secret in ('secret-key', 'private-content', '0.123456'):
            self.assertNotIn(secret, message)

    def test_malformed_json_and_non_finite_values(self):
        self.config.embedding_dimensions = 1
        for raw, code in [(b'not-json', 'embedding_json'),
                          (b'{"data":[{"index":0,"embedding":[1e400]}]}', 'embedding_format')]:
            self.post.return_value = httpx.Response(200, content=raw)
            with self.assertRaises(IngestionError) as error:
                self.client.embed(['a'])
            self.assertEqual(error.exception.code, code)
