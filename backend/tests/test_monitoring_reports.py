from datetime import date, datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent import accounting
from app.api import agent, admin_agent, knowledge_reports
from app.api.auth_dependencies import authenticated_user
from app.core.config import settings
from app.db.dependencies import get_db
from app.knowledge.reports.periods import utc, MONTH, PLATFORM_WEEK
from app.models import User
from app.models.agent import AgentRun, AgentTraceStep, AgentModelCall, AgentToolExecution, OperationAudit
from app.models.knowledge import DailySnapshot, ReportRun


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        for model in (User, AgentRun, AgentModelCall, AgentTraceStep, AgentToolExecution, OperationAudit, DailySnapshot, ReportRun):
            model.__table__.create(engine)
        self.sessions = sessionmaker(engine)
        self.user = SimpleNamespace(id=1, roles=[SimpleNamespace(role_code='admin')])
        app = FastAPI()
        for api in (agent, admin_agent, knowledge_reports):
            app.include_router(api.router)

        def session():
            with self.sessions() as db:
                yield db
        app.dependency_overrides[get_db] = session
        app.dependency_overrides[authenticated_user] = lambda: self.user
        self.client = self.enterContext(TestClient(app))

    def seed_runs(self):
        now = datetime(2026, 12, 8)
        with self.sessions.begin() as db:
            for user_id in (1, 2):
                db.add(User(id=user_id, username=f'u{user_id}', namespace_name=f'u{user_id}', email=f'u{user_id}@test.com',
                            created_at=now, updated_at=now, password_hash='unused'))
            for i in range(12):
                db.add(AgentRun(id=f'{i:02}', request_id=str(i), user_id=1 if i % 2 else 2,
                                trace_id=f't{i}', created_at=datetime(2026, 12, 9) if i == 0 else now,
                                status='running' if i == 10 else 'succeeded',
                                token_usage={'input_tokens': 5, 'output_tokens': 7} if i else None))

    @patch('app.agent.monitoring.fetch_trace')
    def test_local_page_and_scope(self, fetch):
        self.seed_runs()
        page = self.client.get('/admin/agent/runs?scope=all').json()
        self.assertEqual((page['total'], page['page_size'], page['page']), (12, 10, 1))
        self.assertEqual([x['id'] for x in page['items'][:3]], ['00', '11', '10'])
        self.assertEqual(page['items'][1]['username'], 'u1')
        self.assertIsNone(page['items'][1]['total_tokens'])
        self.assertEqual(page['items'][1]['llm']['input_tokens'], 5)
        self.user.roles = []
        page = self.client.get('/agent/runs?scope=all&user_id=2&page_size=2&page=2').json()
        self.assertEqual(page['total'], 6)
        self.assertEqual([item['id'] for item in page['items']], ['07', '05'])
        self.assertTrue(all(item['user_id'] == 1 and 'username' not in item for item in page['items']))
        for suffix in ('trace', 'steps', 'model-calls'):
            self.assertEqual(self.client.get(f'/agent/runs/02/{suffix}?user_id=2').status_code, 404)
        fetch.assert_not_called()
        fetch.return_value = {'status': 'available', 'items': []}
        self.assertEqual(self.client.get('/agent/runs/01/trace').status_code, 200)
        fetch.assert_called_once_with(['t1'], None)
        for path in ('/admin/agent/runs', '/admin/agent/metrics', '/admin/agent/runs/01/steps'):
            self.assertEqual(self.client.get(path).status_code, 403)

    def test_steps_include_run_start_without_tool_call(self):
        self.seed_runs()
        with self.sessions.begin() as db:
            db.get(AgentRun, '01').started_at = datetime(2026, 12, 8)
            db.add(AgentTraceStep(id='init', run_id='01', user_id=1, stage_code='trace_init',
                                  step_kind='stage', status='succeeded', started_at=datetime(2026, 12, 8, 0, 0, 1)))
        for path in ('/admin/agent/runs/01/steps', '/agent/runs/01/steps'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                steps = response.json()['items']
                self.assertEqual([step['stage_code'] for step in steps], ['run_start', 'trace_init'])
                self.assertEqual(steps[0]['duration_ms'], 1000)

    def test_retrieval_step_auth_and_storage(self):
        from app.agent import retrieval_details as rag
        self.seed_runs()
        key = ('chunk-a', 8, 11)
        with patch.object(accounting, 'SessionLocal', self.sessions), accounting.run_scope('01', 1):
            with accounting.Step('tool_dispatch', 'tool', tool='tool1') as parent:
                with accounting.Step('retrieval_auth', 'retrieval') as child:
                    rag.hits(child, [rag.candidate(key, content='private')])
        with patch('app.agent.retrieval_view.documents') as query:
            query.return_value = {key: dict(title='approved', version_number=2, chunk_index=0)}
            for path in ('/admin/agent/runs/01/steps', '/agent/runs/01/steps'):
                result = self.client.get(path).json()
                row = next(s for s in result['items'] if s['stage_code'] == 'retrieval_auth')
                self.assertEqual(row['details']['search_id'], parent.id)
                self.assertEqual(row['parent_step_id'], parent.id)
                self.assertEqual(row['details']['candidates'][0]['title'], 'approved')
                self.assertNotIn('private', str(row))
                self.assertIs(query.call_args.args[1], self.user)
            query.return_value = {}
            self.user.roles = []
            result = self.client.get('/agent/runs/01/steps').json()
            self.assertNotIn('chunk-a', str(result))
            self.assertNotIn('total_count', str(result))
            self.assertIn('partial', str(result))

    def test_ledger_retries_and_coverage(self):
        self.seed_runs()
        with self.sessions.begin() as db:
            run = db.get(AgentRun, '01')
            run.accounting_version = 1
            run.token_usage = {'total_tokens': 99999}
        with patch.object(accounting, 'SessionLocal', self.sessions), accounting.run_scope('01', 1):
            with accounting.Step('final_answer', 'model') as step:
                call = accounting.Request(step, 'model', 'llm')
                call.sent()
                call.sent()
                for value in [5, 7, 7]:
                    call.observe(dict(prompt_tokens=4, completion_tokens=value-4, total_tokens=value))
                call.close('succeeded')
                call.close('failed')
            with accounting.Step('reranker', 'model') as step:
                rank = accounting.Request(step, 'rank', 'reranker')
                rank.sent()
                rank.observe({'total_tokens': 13})
                rank.close('succeeded')
        info = self.client.get('/agent/metrics?scope=all&user_id=2').json()
        self.assertEqual((info['runs'], info['legacy_runs']), (6, 5))
        self.assertEqual(info['llm']['calls'], 2)
        self.assertEqual(info['llm']['missing_calls'], 1)
        self.assertEqual(info['llm']['total_tokens'], 7)
        self.assertEqual(info['llm']['completeness'], 'partial')
        self.assertEqual(info['reranker']['total_tokens'], 13)
        detail = self.client.get('/agent/runs/01/model-calls?page_size=1').json()
        self.assertEqual(detail['total'], 3)
        self.assertEqual(detail['items'][0]['status'], 'unknown')
        self.assertEqual(self.client.get('/agent/runs/01/steps').json()['total'], 2)

    def test_duration_and_tool_scope(self):
        now = datetime(2026, 12, 8)
        with self.sessions.begin() as db:
            for i in range(20):
                db.add(AgentRun(id=str(i), request_id=str(i), user_id=1, status='partial' if i else 'cancelled',
                                created_at=now, duration_ms=i+1, accounting_version=1))
            for i, status in enumerate(('succeeded','denied','failed','awaiting_approval')):
                db.add(AgentToolExecution(id=i+1, run_id='1', user_id=1, tool_call_id=str(i), tool_name='test',
                    authorization_status='denied' if i==1 else 'allowed', execution_status=status,
                    started_at=now, created_at=datetime(2026,12,15)))
        params = {'days':1, 'until':'2026-12-09T00:00:00Z'}
        info = self.client.get('/agent/metrics', params=params).json()
        self.assertEqual((info['completed_count'], info['p95_duration_ms']), (19,19))
        self.assertEqual((info['tool_calls'], info['tool_completed'], info['tool_denied']), (4,2,1))
        rows = self.client.get('/admin/agent/tool-executions',
            params={**params,'time_basis':'run','run_id':'1','tool_call_id':'2'}).json()
        self.assertEqual(rows['total'],1)

    def test_snapshot_scope_and_documents(self):
        day = date(2026, 12, 8)
        start, end = utc(day), utc(date(2026, 12, 9))
        with self.sessions.begin() as db:
            for i, kind in enumerate(('snapshot', 'snapshot', PLATFORM_WEEK, MONTH), 1):
                db.add(ReportRun(id=i, report_type=kind, scope_type='user' if i == 1 else 'platform',
                                 scope_id=2 if i == 1 else 0, period_start=start, period_end=end,
                                 timezone='Asia/Shanghai', status='succeeded', attempt_count=1, generation_attempt=1,
                                 max_attempts=3, document_id=i if i > 2 else None, version_id=i+10 if i > 2 else None))
            db.add(DailySnapshot(scope_type='user', scope_id=2, snapshot_date=day, period_start=start, period_end=end,
                                 status='partial', metrics_data={'point': {'instances.stock': 0}},
                                 data_quality={'missing': ['cpu']}, schema_version=1, collected_at=end))
        row = self.client.get('/knowledge/reports/1/snapshot?scope_id=0').json()
        self.assertEqual((row['scope_id'], row['snapshot_date']), (2, day.isoformat()))
        self.assertEqual(row['metrics_data']['point']['instances.stock'], 0)
        self.assertEqual(row['data_quality']['missing'], ['cpu'])
        for i in (2, 3, 4, 99):
            self.assertEqual(self.client.get(f'/knowledge/reports/{i}/snapshot').status_code, 404)
        items = self.client.get('/knowledge/reports').json()['items']
        self.assertEqual({(r['document_id'], r['version_id']) for r in items if r['report_type'] != 'snapshot'},
                         {(3, 13), (4, 14)})
