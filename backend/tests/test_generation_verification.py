import os
import unittest
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

os.environ.setdefault('DB_PASSWORD', 'offline')
from app.db.base import Base
from app.models import User
from app.models.knowledge import KnowledgeDocument as Document, KnowledgeVersion as Version, KnowledgeChunk as Chunk
from app.knowledge.qdrant_store import INDEXES
from app.knowledge.generation_verification import verify_generation, GenerationVerificationError


class FakeStore:
    name = 'target'
    def __init__(self):
        self.client = self
        self.verified = []
        self.total = 2
        self.schema = {key: SimpleNamespace(data_type=kind) for key, kind in INDEXES.items()}
    def search_schema(self): return True
    def get_collection(self, _): return SimpleNamespace(payload_schema=self.schema)
    def count(self, *args, **kwargs):
        return SimpleNamespace(count=self.total) if kwargs else 2
    def verify(self, doc, rows, current=False):
        self.verified.append((doc.id, [r.chunk_index for r in rows], current))


class GenerationVerificationTests(unittest.TestCase):
    def test_counts_schema_and_current_payload_are_checked(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine, tables=[User.__table__, Document.__table__, Version.__table__, Chunk.__table__])
        with Session(engine) as db:
            db.add(Document(id=1, title='title', source_type='upload', document_type='text', visibility_scope='private',
                            owner_user_id=1, current_version_id=2, status='active'))
            db.add(Version(id=2, document_id=1, version_number=1, status='active', original_filename='x',
                storage_key='x', mime_type='text/plain', file_size=1, content_sha256='a'*64, parser_name='text', chunk_count=2))
            for i in range(2):
                db.add(Chunk(id=i+1, chunk_uid=f'id-{i}', qdrant_point_id=f'id-{i}', document_id=1, version_id=2,
                    chunk_index=i, content='x', token_count=1, source_locator={}, chunk_metadata={},
                    parse_status='succeeded', embedding_status='succeeded', index_status='succeeded'))
            db.commit()
            store = FakeStore()
            self.assertEqual(verify_generation(db, store, batch_size=1), {'versions':1, 'chunks':2})
            self.assertEqual(store.verified, [(1,[0],True),(1,[1],True)])
            store.total = 3
            with self.assertRaises(GenerationVerificationError): verify_generation(db, store)
            store.total = 2
            store.schema.pop('owner_user_id')
            with self.assertRaises(GenerationVerificationError): verify_generation(db, store)
