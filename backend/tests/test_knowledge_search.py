import unittest
from unittest.mock import patch, Mock

from test_knowledge import Documents as Setup
from app.core.config import settings
from app.knowledge.evidence import pack, size
from app.knowledge.identity import identity
from app.knowledge.retriever import fusion
from app.knowledge.reranker_client import RerankerClient
from app.models.knowledge import KnowledgeIndex, KnowledgeChunk
from sqlalchemy import select


class SearchTests(unittest.TestCase):
    setUp = Setup.setUp
    upload = Setup.upload
    run_one = Setup.run_one

    def test_ranking(self):
        self.assertEqual(fusion([['a', 'a', 'b'], ['b', 'c']], 2), ['b', 'a'])
        for invalid in [[0, 0], [1, 2], [-1, 0]]:
            with self.assertRaises(ValueError):
                RerankerClient.parse([dict(index=i, relevance_score=0) for i in invalid], 2)
        with self.assertRaises(ValueError):
            RerankerClient.parse([dict(index=0, relevance_score=float('nan'))], 1)
        packed = pack({'hits': [dict(content='技术知识'*2000), dict(content='完整片段')]}, 3, 600, 400)
        self.assertEqual(packed['hits'][0]['source_id'], 'K4')
        self.assertEqual(packed['hits'][0]['content'], '完整片段')
        self.assertLessEqual(size(packed), 600)

    def test_native_bm25_and_no_payload_text(self):
        from app.knowledge.qdrant_store import QdrantStore, selector
        from qdrant_client import models as m
        store = QdrantStore.__new__(QdrantStore)
        store.name, store.client = 'test', Mock()
        store.dense_threshold = settings.knowledge_dense_score_threshold
        store.bm25_threshold = settings.knowledge_bm25_score_threshold
        store.candidate_stats = {}
        store.client.query_points.return_value.points = []
        filters = selector(visibility_scope='user',owner_user_id=1,is_current=True)
        store.candidates(filters,'reconcile-instances',20,5)
        call = store.client.query_points.call_args.kwargs
        self.assertIsInstance(call['query'],m.TextQuery)
        self.assertEqual(call['using'],'chunk_text')
        self.assertNotIn('chunk_text',call['with_payload'])
        self.assertFalse(call['with_vectors'])

    def test_role_schemas_and_prompt(self):
        from app.agent.tools.platform import build_registry
        from app.agent.prompts.manager import load_prompt
        with patch.object(settings, 'knowledge_retrieval_enabled', True), patch.object(settings,'qdrant_api_key','offline'), patch.object(settings,'knowledge_report_enabled',True):
            tool = build_registry().get('search_knowledge')
            from app.agent.prompts.manager import knowledge_available
            if not knowledge_available():
                self.assertIsNone(tool)
                return
            self.assertNotIn('scope',tool.input_schema.model_json_schema()['properties'])
            self.assertIn('scope',tool.admin_input_schema.model_json_schema()['properties'])
            self.assertEqual(build_registry().get('get_report_metrics').risk_level,'readonly')
            self.assertNotEqual(load_prompt()[1],load_prompt(include_knowledge=True)[1])

    def test_history_rechecks_current_user_and_version(self):
        from types import SimpleNamespace
        from app.agent.retrieval_view import documents
        from app.models.knowledge import KnowledgeDocument
        viewer = SimpleNamespace(status='active', roles=[], id=1)
        with self.sessions.begin() as db:
            db.add(KnowledgeIndex(collection_name=settings.qdrant_collection, identity=identity(), ready=True))
        self.upload()
        self.run_one()
        with self.sessions.begin() as db:
            c = db.scalar(select(KnowledgeChunk))
            key = (c.chunk_uid, c.document_id, c.version_id)
            keys = {key, (c.chunk_uid, 2, c.version_id)}
            self.assertEqual(set(documents(db, viewer, keys)), {key})
            viewer.id = 2
            self.assertEqual(documents(db, viewer, keys), {})
            viewer.roles = [SimpleNamespace(role_code='admin')]
            self.assertEqual(set(documents(db, viewer, keys)), {key})
            db.get(KnowledgeDocument, c.document_id).current_version_id = None
            db.flush()
            self.assertEqual(documents(db, viewer, keys), {})

    def test_scope_before_and_after_rerank(self):
        snapshot = Mock(id=1, model_name='offline')
        self.enterContext(patch('app.services.personal_model_config.resolve_current', return_value=snapshot))
        self.enterContext(patch('app.knowledge.retriever.resolve_version', return_value=snapshot))
        self.enterContext(patch('app.knowledge.platform_index.SessionLocal', self.sessions))
        for key in ('knowledge_retrieval_enabled', 'reranker_model', 'reranker_api_url', 'reranker_api_key'):
            self.enterContext(patch.object(settings, key, True if key.endswith('enabled') else 'offline'))
        with self.sessions.begin() as db:
            db.add(KnowledgeIndex(collection_name=settings.qdrant_collection, identity=identity(), ready=True))
        for self.user in [1, 2]:
            self.upload()
            self.run_one()
        self.user = 1
        self.upload('documents/1/versions')
        with self.sessions() as db:
            keys = [(c.chunk_uid, c.document_id, c.version_id) for c in db.scalars(select(KnowledgeChunk))]
        store = self.enterContext(patch('app.knowledge.retriever.QdrantStore')).return_value
        store.candidates.return_value = keys + [(keys[0][0], 2, 1)]
        embed = self.enterContext(patch('app.knowledge.retriever.EmbeddingClient')).return_value
        embed.embed.return_value = [[0, 1]]
        rank = self.enterContext(patch('app.knowledge.retriever.RerankerClient')).return_value.rank
        rank.return_value = [0]
        def search(**args):
            return self.api.post('search', json={'query': '技术', **args})
        self.assertEqual(search(scope='all').status_code, 422)
        self.assertEqual(search(owner_user_id=2).status_code, 422)
        result = search().json()
        self.assertEqual([h['doc_id'] for h in result['hits']], [1], result)
        self.assertEqual(len(rank.call_args.args[1]), 1)
        self.assertEqual(store.candidates.call_args_list[0].args[0], store.candidates.call_args_list[1].args[0])
        embed.embed.side_effect = RuntimeError
        rank.side_effect = TimeoutError
        self.assertEqual(search().json()['retrieval_mode'], 'bm25')
        self.assertEqual(search().json()['rerank_status'], 'unavailable')
        with patch.object(settings, 'embedding_revision', 'new'):
            self.assertEqual(search().json()['status'], 'unavailable')
        self.run_one()
        self.assertEqual(search().json()['status'], 'unavailable')
        embed.embed.side_effect = None
        self.assertEqual(search().json()['status'], 'no_match')
        store.candidates.side_effect = RuntimeError
        self.assertEqual(search().json()['status'], 'unavailable')


del Setup
