import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from app.agent import accounting, retrieval_details as rag, retrieval_view
from app.agent.evidence_trace import EvidenceTrace
from app.knowledge.reranker_client import RerankerClient
from app.knowledge.retriever import fusion
from app.knowledge.qdrant_store import QdrantStore
from app.core.config import settings


class Retrieval(unittest.TestCase):
    def setUp(self):
        self.enterContext(accounting.run_scope('r', 1))
        self.enterContext(patch.object(accounting, 'persist', return_value=False))
        self.keys = [(f'chunk-{i}', 1, i + 1) for i in range(30)]

    def test_fusion_and_reorder(self):
        dense, sparse = self.keys[:5], self.keys[3:7]
        with accounting.Step('rank_fusion') as step:
            result = fusion([dense, sparse], 6, channels=('dense','bm25'))
        self.assertEqual(result, [self.keys[i] for i in [3,4,0,1,2,5]])
        data = step.details
        self.assertEqual((data['input_count'],data['unique_count'],data['total_count']), (9,7,6))
        first = data['candidates'][0]
        self.assertEqual((first['dense_rank'],first['bm25_rank'], first['fusion_rank']), (4,1,1))
        self.assertAlmostEqual(first['rrf_score'], 1/64 + 1/61)
        self.assertEqual(fusion([['a','a','b'],['b','a']], 2), ['a','b'])
        hits = [rag.candidate(key) for key in self.keys]
        token = rag.ranking.set((hits,'test-model'))
        try:
            with accounting.Step('reranker') as step:
                order = RerankerClient.parse([{'index':i,'relevance_score':0.0} for i in reversed(range(30))],30)
            self.assertEqual(order,list(reversed(range(30))))
            self.assertEqual(step.details['candidates'][0], dict(hits[-1],before_rank=30,after_rank=1,relevance_score=0))
            self.assertEqual(step.details['recorded_count'],20)
            self.assertTrue(step.details['truncated'])
        finally:
            rag.ranking.reset(token)

    def test_channel_scores_and_whitelist(self):
        with patch('app.knowledge.qdrant_store.QdrantClient') as client:
            config = settings.model_copy(update=dict(knowledge_dense_score_threshold=.5,knowledge_bm25_score_threshold=.9))
            store = QdrantStore(config)
            store.evaluation_scores = True
            query = client.return_value.query_points
            query.return_value.points = [SimpleNamespace(id=str(i),score=s,payload=dict(doc_id=1,version_id=1,
                chunk_id=str(i),content='secret')) for i,s in enumerate([.7,float('nan'),.95])]
            for lane,q,expected in [('dense_search',[1.],['0','2']),('bm25_search','words',['2'])]:
                with accounting.Step(lane) as step:
                    result = store.candidates(None,q,8,3)
                self.assertEqual([k[0] for k in result], expected)
                self.assertEqual([rag.key(r) for r in step.details['candidates']],result)
                self.assertEqual(step.details['candidates'][-1]['score'],.95)
                self.assertNotIn('secret',str(step.details))
            self.assertEqual(query.call_count,2)
        step = accounting.Step('dense_search')
        data = dict(schema_version=1, stage='dense_search',total_count=1, prompt='secret',
                    candidates=[rag.candidate(self.keys[0],score=float('inf'),title='secret')])
        step.set_details(data)
        data['candidates'].clear()
        self.assertNotIn('secret',json.dumps(step.details,allow_nan=False))
        self.assertEqual(len(step.details['candidates']),1)
        step.set_details(dict(data,schema_version=2))
        self.assertIsNone(step.details)

    def test_truncated_tail_never_exposes_an_unchecked_document_count(self):
        with patch('app.knowledge.qdrant_store.QdrantClient') as client:
            store = QdrantStore(settings.model_copy(update=dict(knowledge_dense_score_threshold=.3)))
            points = [SimpleNamespace(id=str(i), score=.85,
                       payload=dict(doc_id=1, version_id=1, chunk_id=str(i))) for i in range(24)]
            client.return_value.query_points.return_value.points = points
            for tail_doc in (1, 2):
                points[-1].payload['doc_id'] = tail_doc
                with accounting.Step('dense_search') as step:
                    result = store.candidates(None, [1.], 30, 3)
                self.assertEqual(len(result), 24)
                self.assertEqual(step.details['recorded_count'], 20)
                self.assertLessEqual(len(json.dumps(step.details).encode()), 32768)
                row = dict(id=step.id, stage_code=step.stage, details=step.details)
                allowed = {key: dict(title='current') for key in result[:20]}
                with patch.object(retrieval_view, 'documents', return_value=allowed):
                    retrieval_view.present(None, None, [row], [row])
                if tail_doc == 1:
                    self.assertEqual(row['details_state'], 'truncated')
                    self.assertEqual(row['details']['total_count'], 24)
                else:
                    self.assertEqual(row['details_state'], 'partial')
                    self.assertNotIn('total_count', row['details'])

    def test_hidden_sibling_cannot_leak_via_page(self):
        sid = str(uuid4())
        rows = []
        for i, key in enumerate(self.keys[:2]):
            with accounting.Step('dense_search') as step:
                rag.record(step,[rag.candidate(key,score=.95,accepted_rank=9)],search_id=sid,returned_count=10)
            rows.append(dict(id=step.id,stage_code=step.stage,details=step.details))
        with patch.object(retrieval_view,'documents',return_value={self.keys[0]:dict(title='visible')}):
            retrieval_view.present(None,None,rows[:1],rows)
        data = rows[0]['details']
        self.assertEqual(rows[0]['details_state'],'partial')
        self.assertEqual(data['visible_count'],1)
        self.assertEqual(data['candidates'][0]['visible_index'],1)
        for field in ('returned_count','total_count','accepted_rank','score','chunk-1'):
            self.assertNotIn(field,str(data))

    def test_thread_and_repeated_hits(self):
        async def run(user):
            with accounting.run_scope(str(user), user):
                stages = accounting.Stages()
                trace = EvidenceTrace(stages)
                for i in range(2):
                    with accounting.Step('tool_dispatch') as step:
                        self.assertEqual(await asyncio.to_thread(rag.search.get),step.id)
                        result = {}
                        trace.start(result,step)
                    trace.packed(result,dict(hits=[rag.candidate(self.keys[0],source_id=f'K{i+1}')]),True)
                trace.finish('cancelled',[])
                packed = [r for r in stages.rows if r['stage_code']=='tool_pack']
                self.assertNotEqual(packed[0]['details']['search_id'],packed[1]['details']['search_id'])
                self.assertTrue(all(r['user_id']==user for r in stages.rows))
                for r in stages.rows:
                    if r['stage_code']=='cited_sources':
                        self.assertEqual(r['details']['state'],'unknown')
        async def both():
            await asyncio.gather(run(1),run(2))
        asyncio.run(both())

    def test_migration(self):
        from importlib.util import module_from_spec, spec_from_file_location
        from pathlib import Path
        spec = spec_from_file_location('rag_revision',Path(__file__).parents[1]/'alembic/versions/20261228_18_retrieval_details.py')
        migration = module_from_spec(spec)
        spec.loader.exec_module(migration)
        with sa.create_engine('sqlite://').begin() as db:
            db.exec_driver_sql('CREATE TABLE agent_trace_steps (id INTEGER PRIMARY KEY)')
            migration.op = Operations(MigrationContext.configure(db))
            migration.upgrade()
            migration.downgrade()
            db.exec_driver_sql('INSERT INTO agent_trace_steps VALUES (1)')
            migration.upgrade()
            self.assertEqual(db.exec_driver_sql('SELECT * FROM agent_trace_steps').one(),(1,None))
            migration.downgrade()
            self.assertEqual(db.exec_driver_sql('SELECT * FROM agent_trace_steps').one(),(1,))
