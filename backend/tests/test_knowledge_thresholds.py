import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from app.knowledge.qdrant_store import QdrantStore


class ScoreThresholdTests(unittest.TestCase):
    def test_independent_thresholds_and_invalid_scores(self):
        config = SimpleNamespace(qdrant_url='http://localhost', qdrant_api_key='', qdrant_collection='x',
                                 embedding_dimensions=2, knowledge_dense_score_threshold=.75,
                                 knowledge_bm25_score_threshold=.75)
        with patch('app.knowledge.qdrant_store.QdrantClient') as factory:
            store = QdrantStore(config)
            rows = [SimpleNamespace(id=str(i), score=score, payload={'chunk_id': str(i), 'doc_id': 1, 'version_id': 2})
                    for i, score in enumerate([.74, .75, .8, None, float('nan'), float('inf')])]
            factory.return_value.query_points.return_value.points = rows
            for query in ([.1, .2], 'words'):
                self.assertEqual([r[0] for r in store.candidates(None, query, 10, 1)], ['1', '2'])
                self.assertEqual(factory.return_value.query_points.call_args.kwargs['score_threshold'], .75)
            self.assertEqual(store.candidate_stats['dense']['accepted'], 2)
            self.assertEqual(store.candidate_stats['bm25']['returned'], 6)


if __name__ == '__main__':
    unittest.main()
