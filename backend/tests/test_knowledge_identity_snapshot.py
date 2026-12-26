import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.knowledge.errors import IngestionError
from app.knowledge.identity import check_index, identity
from app.knowledge.reranker_client import RerankerClient


class IdentitySnapshotTests(unittest.TestCase):
    def setUp(self):
        self.config = SimpleNamespace(embedding_api_base_url='https://example.com/v1',
            embedding_model='model-a', embedding_revision='v1', embedding_dimensions=1024,
            embedding_api_key='first', qdrant_collection='collection-a')

    def test_key_rotation_keeps_identity_but_space_changes_do_not(self):
        original = identity(self.config)
        self.config.embedding_api_key = 'second'
        self.assertEqual(identity(self.config), original)
        for name, value in [('embedding_api_base_url', 'https://other.example/v1'),
                            ('embedding_model', 'model-b'), ('embedding_revision', 'v2'),
                            ('embedding_dimensions', 2048)]:
            prior = getattr(self.config, name)
            setattr(self.config, name, value)
            self.assertNotEqual(identity(self.config), original, name)
            setattr(self.config, name, prior)

    def test_check_index_uses_supplied_snapshot_and_rejects_mismatch(self):
        db = MagicMock()
        db.scalar.return_value = SimpleNamespace(ready=True, identity=identity(self.config))
        check_index(db, self.config)
        self.config.embedding_model = 'different'
        with self.assertRaises(IngestionError):
            check_index(db, self.config)

    @patch('app.core.model_transport.checked_sync_client')
    def test_reranker_uses_supplied_snapshot(self, client):
        post = client.return_value.__enter__.return_value.post
        self.config.reranker_api_url = 'https://example.com/rerank'
        self.config.reranker_api_key = 'test-key'
        self.config.reranker_model = 'rank-model'
        self.config.reranker_provider = 'generic'
        post.return_value.json.return_value = {'results': [{'index': 0, 'relevance_score': 0.9}]}
        self.assertEqual(RerankerClient(self.config).rank('query', ['document'], 5), [0])
        self.assertEqual(post.call_args.args[0], self.config.reranker_api_url)
        self.assertEqual(post.call_args.kwargs['json']['model'], 'rank-model')
