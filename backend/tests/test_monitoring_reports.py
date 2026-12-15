from datetime import date, datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agent.monitoring import total_tokens
from app.api import agent, admin_agent, knowledge_reports
from app.api.auth_dependencies import authenticated_user
from app.core.config import settings
from app.db.dependencies import get_db
from app.knowledge.reports.periods import utc, MONTH, PLATFORM_WEEK
from app.models import User
from app.models.agent import AgentRun
from app.models.knowledge import DailySnapshot, ReportRun


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        for model in (User, AgentRun, DailySnapshot, ReportRun):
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

    def test_token_validation(self):
        for value in [None, {}, {'total_tokens': -1}, {'total_tokens': True}, {'input_tokens': 3}]:
            self.assertIsNone(total_tokens(value))
        self.assertEqual(total_tokens({'total_tokens': 12, 'input_tokens': 1, 'output_tokens': 2}), 12)
        self.assertEqual(total_tokens({'total_tokens': 'bad', 'input_tokens': 1, 'output_tokens': 2}), 3)
        self.assertEqual(total_tokens({'total_tokens': 0}), 0)

    @patch('app.agent.observability.fetch_trace')
    def test_admin_page_costs_and_order(self, fetch):
        self.seed_runs()
        fetch.return_value = {'status': 'available', 'items': [
            {'type': 'GENERATION', 'name': name, 'totalCost': 0.01}
            for name in ('summary', 'prompt_router', 'model_call')]}
        page = self.client.get('/admin/agent/runs').json()
        self.assertEqual((page['total'], page['page_size'], page['page']), (12, 10, 1))
        self.assertEqual([x['id'] for x in page['items']], ['00', '11', '10', '09', '08', '07', '06', '05', '04', '03'])
        self.assertEqual(fetch.call_count, 9)
        self.assertNotIn('t1', {call.args[0] for call in fetch.call_args_list})
        self.assertIsNone(page['items'][0]['total_tokens'])
        self.assertEqual(page['items'][1]['total_cost_usd'], 0.03)
        self.assertEqual(page['items'][1]['total_tokens'], 12)
        self.assertFalse(page['items'][2]['cost_available'])
        fetch.side_effect = TimeoutError()
        tail = self.client.get('/admin/agent/runs?page=2').json()
        self.assertEqual([r['id'] for r in tail['items']], ['02', '01'])
        self.assertIsNone(tail['items'][0]['total_cost_usd'])
        self.assertFalse(tail['items'][0]['cost_available'])

    @patch('app.agent.monitoring.fetch_trace')
    @patch('app.agent.monitoring.trace_summary')
    def test_personal_scope_and_trace(self, summary, fetch):
        self.seed_runs()
        self.user.roles = []
        summary.return_value = {'cost_available': True, 'total_cost_usd': 0, 'generation_count': 1}
        page = self.client.get('/agent/runs?user_id=2&page_size=2&page=2').json()
        self.assertEqual(page['total'], 6)
        self.assertEqual(page['usd_to_cny_rate'], settings.usd_to_cny_rate)
        self.assertEqual([item['id'] for item in page['items']], ['07', '05'])
        self.assertTrue(all(item['user_id'] == 1 and 'username' not in item for item in page['items']))
        self.assertEqual(page['items'][0]['total_cost_usd'], 0)
        self.assertEqual(self.client.get('/agent/runs/02/trace?user_id=2').status_code, 404)
        fetch.assert_not_called()
        fetch.return_value = {'status': 'available', 'items': []}
        self.assertEqual(self.client.get('/agent/runs/01/trace?cursor=next').status_code, 200)
        fetch.assert_called_once_with('t1', 'next')
        for path in ('/admin/agent/runs', '/admin/agent/runs/01/trace', '/knowledge/reports/1/snapshot'):
            self.assertEqual(self.client.get(path).status_code, 403)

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
