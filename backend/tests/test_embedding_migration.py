"""Offline integration of the SQL state machine with in-memory Qdrant/provider doubles."""
import base64
import os
import unittest
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault('DB_PASSWORD', 'offline')
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from app.core.config import settings
from app.db.base import Base
from app.models import User
from app.models.knowledge import (KnowledgeDocument as D, KnowledgeVersion as V, KnowledgeChunk as C,
    KnowledgeIndex, KnowledgeJob, KnowledgeAudit, utcnow)
from app.models.embedding import Generation, IndexControl, BuildVersion, StagedChunk
from app.knowledge import index_migration as worker, index_admin as service
from app.knowledge.platform_index import permit_write, active_config
from app.knowledge.qdrant_store import INDEXES, payload
from app.api.embedding import Proposal, status


class Store:
    def __init__(self, cfg, **kwargs):
        self.name = cfg.qdrant_collection
        self.client = self

    def info(self): return NS()
    def collection_exists(self, name): return name in self.collections
    def create_collection(self, name, metadata, **kw):
        assert name not in self.collections
        self.collections[name] = NS(config=NS(metadata=metadata), points={},
            payload_schema={k:NS(data_type=v) for k,v in INDEXES.items()})
    def get_collection(self, name): return self.collections[name]
    def update_collection(self, name, metadata): self.collections[name].config.metadata.update(metadata)
    def delete_collection(self, name): return bool(self.collections.pop(name))
    def ensure(self, **kwargs): pass
    def search_schema(self): return True
    def query_points(self, **kwargs): return []
    def close(self): pass
    @property
    def points(self): return self.collections[self.name].points
    def count(self, key, exact=False):
        if exact: return NS(count=len(self.points))
        return sum(p['version_id'] == key for p in self.points.values())
    def upsert(self, doc, chunks, vectors):
        for c in chunks: self.points[c.chunk_uid] = payload(doc, c)
    def verify(self, doc, chunks, current=False):
        for c in chunks:
            assert self.points[c.chunk_uid] == dict(payload(doc,c), is_current=current)
    def mark(self, version_id, current):
        for p in self.points.values():
            if p['version_id'] == version_id: p['is_current'] = current


class MigrationTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine, tables=[m.__table__ for m in (User, D, V, C, KnowledgeIndex, KnowledgeJob,
            KnowledgeAudit, Generation, IndexControl, BuildVersion, StagedChunk)])
        self.db = sessionmaker(engine)
        Store.collections = {}
        for module in (worker,service):
            self.enterContext(patch.object(module,'QdrantStore',Store))
        self.enterContext(patch.object(settings, 'model_service_master_key', base64.urlsafe_b64encode(b'z'*32).decode()))
        self.enterContext(patch.object(service,'capacity',return_value={}))
        self.enterContext(patch.object(worker.EmbeddingClient,'embed',return_value=[[1.,0.]]))
        with self.db.begin() as db: db.add(IndexControl(id=1))

    def start(self, model):
        body = Proposal(model=model, endpoint='https://models.example/v1', dimensions=2, api_key='test-key')
        with self.db() as db:
            proposal = service.preview(db, 1, body)
            db.commit()
        with self.db() as db:
            result = service.submit(db, 1, proposal['id'], None)
            db.commit()
            return result['id']

    def advance(self, until):
        for _ in range(15):
            with self.db.begin() as db:
                state = db.get(IndexControl, 1)
                job = db.get(Generation, state.job_id) if state.job_id else None
                if (job.status if job else None) == until: return
                self.assertTrue(worker.step(db))
        self.fail('did not reach target state')

    def test_switch_preserves_acl_and_history_then_cleans_only_retired_index(self):
        first = self.start('old')
        self.advance(None)
        with self.db.begin() as db:
            old = db.get(Generation,first)
            self.assertEqual(old.status,'active',old.error)
            db.add(D(id=1,title='test',source_type='upload',document_type='manual',visibility_scope='user',
                     owner_user_id=9,current_version_id=2,status='active'))
            for i in (1,2):
                db.add(V(id=i,document_id=1,version_number=i,status='active' if i==2 else 'superseded',
                    original_filename='doc',storage_key=str(i),mime_type='text/plain',file_size=2,content_sha256='a'*64,
                    parser_name='text',chunk_count=1,embedding_identity=old.identity,embedding_model=old.model,
                    embedding_dimension=2,index_generation=old.collection))
                uid = str(uuid4())
                db.add(C(document_id=1,version_id=i,chunk_uid=uid,qdrant_point_id=uid,chunk_index=0,content='text',
                    token_count=1,source_locator={},chunk_metadata={},parse_status='succeeded',
                    embedding_status='succeeded',index_status='succeeded'))
        second = self.start('new')
        self.advance('switching')
        with self.db.begin() as db:
            self.assertEqual(active_config(db, db.get(IndexControl,1)).embedding_model,'old')
            with self.assertRaises(HTTPException): permit_write(db)
        self.advance(None)
        with self.db.begin() as db:
            active = db.get(Generation,second)
            self.assertEqual(active.status,'active',active.error)
            self.assertEqual(db.get(IndexControl,1).active_id,second)
            self.assertEqual({v.index_generation for v in db.scalars(select(V))},{active.collection})
            self.assertEqual([(p['owner_user_id'],p['is_current']) for p in Store.collections[active.collection].points.values()],
                             [(9,False),(9,True)])
            worker.cleanup(db)
            self.assertEqual(len(Store.collections),2)
            db.get(Generation,first).cleanup_after = utcnow()-timedelta(seconds=1)
        with self.db.begin() as db: worker.cleanup(db)
        self.assertEqual(len(Store.collections),1)
        self.start('new')
        with self.db() as db:
            self.assertEqual(db.get(IndexControl,1).active_id,second)
            self.assertEqual(db.get(Generation,second).key_version,3)
            self.assertEqual(set(status(db,NS(roles=[]))),{'configured','frozen'})

    def test_cancel_and_wrong_collection_marker_keep_old_pointer(self):
        first = self.start('old')
        self.advance(None)
        second = self.start('replacement')
        self.advance('switching')
        with self.db.begin() as db: db.get(IndexControl,1).cancel = True
        self.advance(None)
        with self.db.begin() as db:
            self.assertEqual(db.get(IndexControl,1).active_id, first)
            row = db.get(Generation,second)
            self.assertEqual(row.status,'cancelled')
            row.cleanup_after = utcnow()-timedelta(seconds=1)
            Store.collections[row.collection].config.metadata.clear()
        with self.db.begin() as db:
            worker.cleanup(db)
            self.assertEqual(db.get(Generation,second).cleanup_state,'retry')
            self.assertEqual(len(Store.collections),2)

    def test_explicit_adoption_and_failed_validation(self):
        self.enterContext(patch.multiple(settings, embedding_model='original', embedding_revision='v1',
            embedding_dimensions=2, embedding_api_base_url='https://model.example/v1', embedding_api_key='test-key',
            qdrant_collection='legacy'))
        Store(settings).create_collection('legacy', {})
        with self.db.begin() as db:
            db.add(KnowledgeIndex(collection_name='legacy', ready=True, identity=service.identity(settings)))
        with self.db() as db:
            draft = service.preview(db, 1, Proposal(adopt=True))
            db.commit()
            service.submit(db, 1, draft['id'], None)
            db.commit()
        self.advance(None)
        with self.db() as db:
            self.assertEqual(db.get(IndexControl,1).active_id, draft['id'])
            self.assertEqual(active_config(db,db.get(IndexControl,1)).qdrant_collection, 'legacy')
        target = self.start('replacement')
        self.advance('verifying')
        with self.db() as db:
            Store.collections[db.get(Generation,target).collection].payload_schema.pop('owner_user_id')
        self.advance(None)
        with self.db() as db:
            self.assertEqual(db.get(Generation,target).status, 'failed')
            self.assertEqual(db.get(IndexControl,1).active_id, draft['id'])
            permit_write(db)
