import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault('DB_PASSWORD', 'offline')
from app.api.auth_dependencies import authenticated_user
from app.api.knowledge import router
from app.core.config import settings
from app.db.dependencies import get_db
from app.db.base import Base
from app.models import User
from app.models.embedding import IndexControl, Generation
from app.models.knowledge import KnowledgeDocument, KnowledgeJob as Job, KnowledgeChunk as Chunk, utcnow
from app.knowledge import job_queue as queue
from app.knowledge.errors import IngestionError, LeaseLost
from app.knowledge.ingestion_service import Ingestion
from app.knowledge.embedding_client import EmbeddingClient
from app.knowledge.parser_registry import parse
from app.knowledge.chunker import split
from app.knowledge.qdrant_store import QdrantStore


class Documents(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine, tables=[User.__table__, Generation.__table__, IndexControl.__table__] + [t for name, t in Base.metadata.tables.items()
                                                                   if name.startswith('knowledge_')])
        self.sessions = sessionmaker(engine)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for obj, key, value in [(queue, 'SessionLocal', self.sessions),
                                (settings, 'knowledge_storage_path', self.temp.name),
                                (settings, 'embedding_model', 'offline'), (settings, 'embedding_dimensions', 2),
                                (settings, 'embedding_api_key', 'dummy'), (settings, 'embedding_api_base_url', 'http://mock')]:
            self.enterContext(patch.object(obj, key, value))
        with self.sessions.begin() as db:
            db.add(IndexControl(id=1))
            for n in (1, 2, 3):
                db.add(User(id=n, username=f'u{n}', namespace_name=f'u{n}', email=f'u{n}@test.com',
                            created_at=utcnow(), updated_at=utcnow(), password_hash='unused'))

        def session():
            with self.sessions() as db:
                yield db
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = session
        app.dependency_overrides[authenticated_user] = lambda: SimpleNamespace(
            id=self.user, status='active', roles=[SimpleNamespace(role_code='admin')] if self.user == 3 else [])
        self.api = self.enterContext(TestClient(app, base_url='http://test/knowledge/'))
        self.user = 1
        self.embed = Mock(config=settings)
        self.embed.embed.side_effect = lambda texts: [[0.0, 1.0] for _ in texts]
        self.store = Mock()
        self.points = {}
        self.store.upsert.side_effect = lambda doc, rows, vs: self.points.update({c.chunk_uid: c.version_id for c in rows})
        self.store.count.side_effect = lambda version: list(self.points.values()).count(version)

    def upload(self, path='documents', **data):
        response = self.api.post(path, files={'file': ('test.md', b'# Hello\nworld', 'text/plain')}, data=data)
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def run_one(self):
        lease = queue.claim()
        self.assertTrue(queue.heartbeat(lease))
        Ingestion(lease, self.embed, self.store).run()
        return self.api.get(f'jobs/{lease.id}').json()

    def test_permissions_and_download(self):
        mine = self.upload(owner_user_id=2, visibility_scope='platform')
        self.user = 2
        other = self.upload()
        self.user = 3
        self.upload()
        self.assertEqual(self.api.get('documents').json()['total'], 3)
        self.assertEqual(self.api.get('documents?visibility_scope=platform').json()['total'], 1)
        self.assertEqual(self.api.get('documents?owner=u1').json()['total'], 1)
        self.user = 1
        items = self.api.get('documents').json()['items']
        self.assertEqual([(r['owner_user_id'], r['visibility_scope']) for r in items], [(1, 'user')])
        doc, v = other['document_id'], other['version_id']
        for path in [f'documents/{doc}', f'documents/{doc}/versions', f'documents/{doc}/download?version_id={v}',
                     f'documents/{doc}/versions/{v}/chunks', f'jobs/{other["id"]}', f'documents/1/download?version_id={v}']:
            self.assertEqual(self.api.get(path).status_code, 404)
        self.assertEqual(self.api.post(f'jobs/{other["id"]}/retry').status_code, 404)
        self.assertEqual(self.api.delete(f'documents/{doc}').status_code, 404)
        self.assertEqual(self.api.get(f'documents/1/download?version_id={mine["version_id"]}').content, b'# Hello\nworld')

    def test_creator_filter_and_platform_visibility(self):
        self.user = 3
        with self.sessions.begin() as db:
            db.get(User, 3).username = 'admin'
            db.get(User, 3).updated_at = utcnow()
        self.upload(title='面试题.docx')
        self.upload(title='Prometheus_Grafana部署手册.md')
        with self.sessions.begin() as db:
            db.get(KnowledgeDocument, 2).created_by = None
        result = self.api.get('documents?creator=admin').json()
        self.assertEqual(result['total'], 1)
        for row in (result['items'][0], self.api.get('documents/1').json()):
            self.assertEqual(row['creator_username'], 'admin')
            self.assertEqual(row['visibility_scope'], 'platform')
            self.assertIsNone(row['owner_username'])
            self.assertIsNone(row['owner_user_id'])
        self.assertEqual(self.api.get('documents?owner=admin').json()['total'], 0)
        self.assertIsNone(self.api.get('documents/2').json()['creator_username'])
        self.user = 1
        self.assertEqual(self.api.get('documents?creator=admin').json()['total'], 0)
        self.assertEqual(self.api.get('documents/1').status_code, 404)

    def test_version_failure_retry_and_cleanup(self):
        first = self.upload()
        self.assertEqual(self.run_one()['status'], 'succeeded')
        second = self.upload('documents/1/versions')
        self.assertEqual(first['document_id'], second['document_id'])
        def current():
            return self.api.get('documents/1').json()['current_version']

        self.assertEqual(current(), 1)
        self.store.upsert.side_effect = IngestionError('index', '写入失败')
        self.assertEqual(self.run_one()['status'], 'failed')
        self.assertEqual(current(), 1)
        self.store.upsert.side_effect = lambda doc, rows, vs: self.points.update({c.chunk_uid: c.version_id for c in rows})
        self.assertEqual(self.api.post('jobs/2/retry').status_code, 202)
        self.assertEqual(self.run_one()['status'], 'succeeded')
        self.assertEqual(current(), 2)
        self.assertEqual([v['status'] for v in self.api.get('documents/1/versions').json()], ['active', 'superseded'])
        self.assertEqual(self.api.get('documents/1/versions/2/chunks?page_size=1').json()['total'], 1)
        self.assertEqual(self.api.delete('documents/1').status_code, 202)
        self.assertEqual(self.api.get('documents/1/download').status_code, 404)
        self.assertEqual(self.run_one()['status'], 'succeeded')
        self.assertFalse(list(Path(self.temp.name).iterdir()))

    def test_interrupted_switch_restores_committed_version(self):
        self.upload()
        self.run_one()
        self.upload('documents/1/versions')
        flags = {1: True}

        def interrupted(version, current):
            flags[version] = current
            if version == 2 and current:
                raise IngestionError('switch', '状态同步中断')

        self.store.mark.side_effect = interrupted
        self.assertEqual(self.run_one()['status'], 'failed')
        self.assertEqual(self.api.get('documents/1').json()['current_version'], 1)
        queue.reconcile_switch(self.store)
        self.assertEqual(flags, {1: True, 2: False})

    def test_lease_replay_no_duplicates(self):
        self.upload()
        lease = queue.claim()
        self.store.verify.side_effect = LeaseLost()
        with self.assertRaises(LeaseLost):
            Ingestion(lease, self.embed, self.store).run()
        self.assertIsNone(queue.claim())
        with self.sessions.begin() as db:
            db.get(Job, 1).lease_until = utcnow() - timedelta(seconds=5)
        self.store.verify.side_effect = None
        self.assertEqual(self.run_one()['status'], 'succeeded')
        self.assertFalse(queue.heartbeat(lease))
        self.assertEqual(len(self.points), 1)
        with self.sessions() as db:
            self.assertEqual(db.scalar(select(func.count(Chunk.id))), 1)

    def test_dimension_and_retry_policy(self):
        self.upload()
        post = Mock(return_value=httpx.Response(200, json={'data': [{'index': 0, 'embedding': [1]}]}))
        self.embed = EmbeddingClient(settings, post)
        self.assertEqual(self.run_one()['error_code'], 'embedding_dimension')
        self.assertEqual(self.api.get('documents/1/versions/1/chunks').json()['items'][0]['embedding_status'], 'failed')
        self.assertIsNone(self.api.get('documents/1').json()['current_version_id'])
        self.store.upsert.assert_not_called()
        for doc in (self.api.get('documents').json()['items'][0], self.api.get('documents/1').json()):
            self.assertEqual(doc['chunk_count'], 1)
            self.assertIsNone(doc['current_version'])
        post.return_value = httpx.Response(200, json={'data': [{'index': 0, 'embedding': [1, 0]}]})
        retry_job = self.api.post('jobs/1/retry').json()
        self.assertEqual(retry_job['version_id'], 1)
        with patch('app.knowledge.parser_registry.parse', side_effect=AssertionError('unexpected reparse')):
            self.assertEqual(self.run_one()['status'], 'succeeded')
        self.assertEqual(self.api.get('documents/1').json()['current_version'], 1)
        for code, retry in [(401, False), (429, True), (503, True)]:
            post.return_value = httpx.Response(code)
            with self.assertRaises(IngestionError) as error:
                self.embed.embed(['test'])
            self.assertEqual(error.exception.retryable, retry)

    def test_invalid_file(self):
        for file in [('a.pdf', b'fake', 'application/pdf'), ('../a.txt', b'hello', 'text/plain'),
                     ('a.exe', b'data', 'application/octet-stream'), ('a.png', b'abc', 'image/jpeg')]:
            self.assertIn(self.api.post('documents', files={'file': file}).status_code, (415, 422))

    def test_restore_and_prune(self):
        self.upload()
        self.run_one()
        self.upload('documents/1/versions')
        self.run_one()
        queue.reconcile_switch(self.store)
        self.assertEqual(self.api.post('documents/1/versions/1/prune').status_code,403)
        self.assertEqual(self.api.post('documents/1/versions/1/restore').status_code,202)
        self.assertEqual(self.run_one()['status'],'succeeded')
        self.assertEqual(self.api.get('documents/1').json()['current_version'],1)
        self.user = 3
        self.assertEqual(self.api.post('documents/1/versions/2/prune').status_code,202)
        self.assertEqual(self.run_one()['status'],'succeeded')
        self.assertEqual(self.api.get('documents/1/download?version_id=2').status_code,200)

    def test_qdrant_payload_verification(self):
        self.upload()
        store = QdrantStore.__new__(QdrantStore)
        store.client, store.name, store.dimension = Mock(), 'offline', 2
        self.store.verify.side_effect = store.verify
        store.client.retrieve.return_value = []
        self.assertEqual(self.run_one()['error_code'], 'point_mismatch')
        self.assertIsNone(queue.claim())
        self.assertIsNone(self.api.get('documents/1').json()['current_version_id'])


class Formats(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_text(self):
        path = self.root / 'test.md'
        path.write_text('# 安装\n## 配置\n' + '中文文本' * 30, encoding='gb18030')
        for ext in ('md', 'txt'):
            blocks = parse(path, ext, Mock())
            chunks = list(split(blocks, tokenizer='cl100k_base', size=20, overlap=4))
            self.assertGreater(len(chunks), 2)
            self.assertTrue(all('�' not in text and count <= 20 for text, count, loc in chunks))
        self.assertEqual(parse(path, 'md', Mock())[-1].locator['heading'], '安装 / 配置')

    def test_pdf_and_image(self):
        import pymupdf
        from PIL import Image
        image = self.root / 'test.png'
        Image.new('RGB', (64, 64), 'white').save(image)
        path = self.root / 'test.pdf'
        with pymupdf.open() as doc:
            doc.new_page().insert_text((35, 50), 'Native text')
            doc.new_page().insert_image(pymupdf.Rect(0, 0, 64, 64), filename=str(image))
            doc.save(path)
        provider = Mock()
        provider.recognize.return_value = '扫描内容'
        blocks = parse(path, 'pdf', Mock(), provider)
        self.assertIn('Native text', blocks[0].text)
        self.assertEqual(blocks[1].text, '扫描内容')
        provider.recognize.assert_called_once()
        self.assertEqual(parse(image, 'png', Mock(), provider)[0].text, '扫描内容')

    def test_office(self):
        from docx import Document
        from openpyxl import Workbook
        from pptx import Presentation
        doc = Document()
        doc.add_heading('Heading', 1)
        doc.add_table(rows=1, cols=1).cell(0, 0).text = 'table'
        doc.save(self.root / 'a.docx')
        self.assertEqual(parse(self.root / 'a.docx', 'docx', Mock())[-1].text, 'table')
        book = Workbook()
        book.active.append(['test'])
        book.save(self.root / 'a.xlsx')
        self.assertEqual(parse(self.root / 'a.xlsx', 'xlsx', Mock())[0].text, 'A1=test')
        ppt = Presentation()
        ppt.slides.add_slide(ppt.slide_layouts[0]).shapes.title.text = 'title'
        ppt.save(self.root / 'a.pptx')
        self.assertIn('title', parse(self.root / 'a.pptx', 'pptx', Mock())[0].text)
