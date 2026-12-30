import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.api.system_logs import router
from app.db.dependencies import get_db
from app.models.system_logs import tables, now, Event, Alert, Notice, Incident, Rule
from app.services import system_logs as logs
from app.services.system_alerts import observe, seed, terminal_sample
from app.agent.tools.logs import NAMES
from app.agent.tools.platform import build_registry


class Logs(unittest.TestCase):
    def setUp(self):
        engine = sa.create_engine(
            'sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool
        )
        self.addCleanup(engine.dispose)
        for t in tables:
            t.create(engine)
        self.sessions = sessionmaker(engine)
        self.user = SimpleNamespace(id=1, roles=[], status='active')
        app = FastAPI()
        app.include_router(router)

        def db():
            with self.sessions() as session:
                yield session

        app.dependency_overrides[get_db] = db
        app.dependency_overrides[authenticated_user] = lambda: self.user
        self.client = TestClient(app)

    def test_manifests(self):
        from pathlib import Path
        import yaml

        directory = Path(__file__).parents[2] / 'deploy/kubernetes'
        config = yaml.safe_load((directory / 'configmap.yaml').read_text(encoding='utf8'))
        self.assertNotIn('SYSTEM_LOGS_ENABLED', config['metadata'])
        self.assertEqual(config['data']['SYSTEM_LOGS_ENABLED'], 'true')
        self.assertEqual(config['data']['SYSTEM_ALERTS_ENABLED'], 'true')
        docs = list(yaml.safe_load_all((directory / 'backend/system-alerts.yaml').read_text(encoding='utf8')))
        jobs = [doc['spec'] for doc in docs if doc['kind'] == 'CronJob']
        self.assertEqual(len(jobs), 2)
        for job in jobs:
            self.assertEqual(job['concurrencyPolicy'], 'Forbid')
            task = job['jobTemplate']['spec']['template']['spec']['containers'][0]
            self.assertEqual(task['envFrom'][0]['configMapRef']['name'], config['metadata']['name'])
        for role in (d for d in docs if d['kind'] == 'Role'):
            for rule in role['rules']:
                self.assertTrue(set(rule['verbs']) <= {'list', 'get'})

    def test_security(self):
        self.assertEqual(self.client.get('/admin/logs/events').status_code, 403)
        registry = build_registry()
        self.assertFalse(set(NAMES).intersection(t.name for t in registry.visible({'user'})))
        for name in NAMES:
            self.assertEqual(registry.get(name).risk_level, 'readonly')
        self.user.roles = [SimpleNamespace(role_code='admin')]
        self.assertEqual(self.client.get('/admin/logs/correlations').status_code, 422)
        self.assertEqual(self.client.get('/admin/logs/events').json()['total'], 0)
        overview = self.client.get('/admin/logs/overview').json()
        self.assertEqual(overview['top_errors'], [])
        self.assertEqual(overview['active'], [])
        self.assertGreater(len(self.client.get('/admin/logs/alert-rules').json()['items']), 8)

    def test_log_tool_queries(self):
        from app.models.agent import AgentRun, AgentTraceStep
        from app.agent.tools.logs import SCHEMAS, lookup

        for table in (AgentRun.__table__, AgentTraceStep.__table__):
            table.create(self.sessions.kw['bind'])
        with self.sessions.begin() as db:
            db.add(
                AgentRun(
                    id='r',
                    request_id='q',
                    user_id=1,
                    status='failed',
                    created_at=now(),
                    health_status='failed',
                    failure_event_id='e',
                )
            )
            logs.store(
                db,
                Event(
                    id='e',
                    occurred_at=now(),
                    module='agent',
                    stage_code='run_exception',
                    outcome='failed',
                    run_id='r',
                    level='ERROR',
                    error_code='TIMEOUT',
                ),
            )
            incident = db.scalar(sa.select(Incident))

            def query(name, **params):
                return lookup(name, db, self.user, SCHEMAS[name](**params))

            with self.assertRaises(PermissionError):
                query('get_log_event_detail', event_id='e')
            self.user.roles = [SimpleNamespace(role_code='admin')]
            self.assertEqual(query('search_system_logs')['items'][0]['id'], 'e')
            self.assertEqual(
                query('get_log_event_detail', event_id='e')['diagnostic']['diagnostic_code'], 'TIMEOUT'
            )
            self.assertEqual(query('get_correlated_events', run_id='r')['items'][0]['id'], 'e')
            self.assertEqual(query('get_error_group_detail', incident_id=incident.id)[0]['event_ids'], ['e'])
            self.assertEqual(query('get_error_statistics')['items'][0]['count'], 1)
            self.assertEqual(query('diagnose_agent_run', run_id='r')['primary_failure']['event_id'], 'e')

    def test_idempotence(self):
        def event(key):
            return Event(
                id=key,
                occurred_at=now(),
                module='agent',
                stage_code='model',
                level='ERROR',
                error_code='TIMEOUT',
            )

        with self.sessions.begin() as db:
            for key in ['a', 'a', 'b']:
                logs.store(db, event(key))
            group = db.scalar(sa.select(Incident))
            self.assertEqual(group.count, 2)
            group.status = 'resolved'
            group.active_key = None
            logs.store(db, event('c'))
            self.assertEqual(len(db.scalars(sa.select(Incident)).all()), 2)

    def test_alert_transitions(self):
        with self.sessions.begin() as db:
            seed(db)
            rule = db.get(Rule, 'mysql')
            start = now()
            for offset, value in enumerate([1, 1, 1, 1, None, 0, 0]):
                for _ in range(2):
                    observe(db, rule, 'mysql', value, start + timedelta(minutes=offset))
                if 2 <= offset <= 5:
                    self.assertEqual(db.scalar(sa.select(Alert)).status, 'firing')
            self.assertEqual(db.scalar(sa.select(Alert)).status, 'recovered')
            self.assertEqual(
                db.scalars(sa.select(Notice.kind).order_by(Notice.created_at)).all(), ['firing', 'recovered']
            )

    def test_job_watermark(self):
        stamp = now()
        for i, (key, state) in enumerate(
            [('a', 'Failed'), ('a', 'Failed'), ('b', 'Failed'), ('c', 'Failed'), ('d', 'Complete')]
        ):
            with self.sessions.begin() as db:
                seed(db)
                rule = db.get(Rule, 'jobs')
                ended = stamp + timedelta(seconds=ord(key) - ord('a'))
                scope, value, evidence, result, *source = terminal_sample(
                    db, rule, 'backup', [(ended, key, state)] * 2
                )
                observe(db, rule, scope, value, stamp + timedelta(minutes=i), evidence, result, *source)
                if i < 3:
                    self.assertIsNone(db.scalar(sa.select(Alert)))
                else:
                    self.assertEqual(db.scalar(sa.select(Alert)).status, 'firing' if i == 3 else 'recovered')

    def test_stale_ratio_cannot_recover(self):
        with self.sessions.begin() as db:
            seed(db)
            rule = db.get(Rule, 'agent')
            stamp = now()
            for i, (v, idx) in enumerate([(20, 0), (10, 1), (10, 1), (10, 2), (10, 3)]):
                observe(
                    db,
                    rule,
                    'platform',
                    v,
                    stamp + timedelta(minutes=i),
                    source=(stamp + timedelta(minutes=idx), str(idx)),
                )
                self.assertEqual(db.scalar(sa.select(Alert)).status, 'firing' if i < 4 else 'recovered')

    def test_top_level_failure(self):
        from app.models.agent import AgentTraceStep

        AgentTraceStep.__table__.create(self.sessions.kw['bind'])
        run = SimpleNamespace(
            id='r',
            user_id=1,
            status='failed',
            health_status='failed',
            failure_event_id='e',
            failure_step_id=None,
        )
        with self.sessions.begin() as db:
            db.add(
                Event(
                    id='e',
                    run_id='r',
                    actor_user_id=1,
                    stage_code='run_exception',
                    occurred_at=now(),
                    error_code='TIMEOUT',
                    outcome='failed',
                )
            )
            result = logs.diagnosis(db, run)
            self.assertEqual(result['primary_failure']['diagnostic_code'], 'TIMEOUT')
            run.id = 'different'
            self.assertIsNone(logs.diagnosis(db, run)['primary_failure'])

    def test_safe_errors(self):
        error = ValueError('sk-secret')
        error.code = 'untrusted'
        self.assertNotIn('untrusted', str(logs.classify_error(error, 'query')))
        error.status_code = 403
        for dep, code in [('kubernetes', 'K8S_RBAC'), ('llm', 'MODEL_FORBIDDEN')]:
            result = logs.classify_error(error, 'query', dep)
            self.assertEqual(result['diagnostic_code'], code)
            self.assertNotIn('sk-secret', str(result))
        with (
            patch.object(logs.settings, 'system_logs_enabled', True),
            patch.object(logs, 'start'),
            patch.object(logs, 'pending') as q,
        ):
            logs.emit_event(
                'agent', 'query', 'failed', error=error, password='secret', body='secret', route='?secret'
            )
            self.assertNotIn('secret', str(q.put_nowait.call_args))

    def test_migration_preserves_history(self):
        from pathlib import Path
        from importlib.util import spec_from_file_location, module_from_spec
        from alembic.operations import Operations
        from alembic.migration import MigrationContext

        path = Path(__file__).parents[1] / 'alembic/versions/20261229_19_system_logs.py'
        spec = spec_from_file_location('log_revision', path)
        revision = module_from_spec(spec)
        spec.loader.exec_module(revision)
        with sa.create_engine('sqlite://').begin() as db:
            for name in ('agent_runs', 'agent_trace_steps'):
                db.exec_driver_sql('CREATE TABLE ' + name + ' (id INTEGER PRIMARY KEY)')
                db.exec_driver_sql('INSERT INTO ' + name + ' VALUES (1)')
            revision.op = Operations(MigrationContext.configure(db))
            revision.upgrade()
            self.assertEqual(
                db.exec_driver_sql('SELECT id,error_detail FROM agent_trace_steps').one(), (1, None)
            )
            revision.downgrade()
            self.assertEqual(db.exec_driver_sql('SELECT * FROM agent_runs').one(), (1,))

    def test_readonly_selection(self):
        from app.agent.tools.selection import select_tools

        tools = build_registry(enable_writes=True).visible({'admin'})
        for question, name in [
            ('只读诊断：分析 run_id 并删除实例', 'diagnose_agent_run'),
            ('最近哪些告警未恢复', 'search_system_logs'),
            ('只读诊断：event_id', 'get_log_event_detail'),
        ]:
            available, _ = select_tools(tools, {'admin'}, question, ['platform_maintenance'])
            self.assertIn(name, [t.name for t in available])
            self.assertTrue(all(t.risk_level == 'readonly' for t in available))

    def test_receipts_and_version(self):
        self.user.roles = [SimpleNamespace(role_code='admin')]
        with self.sessions.begin() as db:
            db.add(Notice(id='n', alert_id='a', kind='firing', message='test'))
        path = '/admin/logs/notifications'
        response = self.client.get(path).json()
        self.assertEqual(response['unread'], 1)
        self.assertEqual(
            self.client.post(path + '/read-all', params={'until': response['watermark']}).status_code, 200
        )
        self.assertEqual(self.client.get(path).json()['unread'], 0)
        self.assertEqual(self.client.get(path, params={'read': False}).json()['total'], 0)
        self.assertEqual(self.client.get(path, params={'read': True}).json()['total'], 1)
        self.user.id = 2
        self.assertEqual(self.client.get(path).json()['unread'], 1)
        path = '/admin/logs/alert-rules'
        self.client.get(path)
        payload = {'expected_version': 1, 'threshold': 45}
        self.assertEqual(self.client.patch(path + '/agent', json=payload).status_code, 200)
        self.assertEqual(self.client.patch(path + '/agent', json=payload).status_code, 409)

    def test_writer_context(self):
        from app.models.agent import AgentRun

        logs.install(self.sessions)
        AgentRun.__table__.create(self.sessions.kw['bind'])
        with patch.object(logs, 'emit_event') as emit:
            with self.sessions.begin() as db:
                db.add(AgentRun(id='r', request_id='q', user_id=1, status='running', created_at=now()))
            self.assertEqual(emit.call_args.kwargs['run_id'], 'r')
            with self.sessions.begin() as db:
                run = db.get(AgentRun, 'r')
                self.assertEqual(run.health_status, 'in_progress')
                run.status = 'failed'
            with self.sessions() as db:
                self.assertEqual(db.get(AgentRun, 'r').health_status, 'failed')
