import asyncio
import subprocess
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app import main as app_main
from app import dependency_wait
from app.core.config import settings


class CheckpointManagerTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovers_reuses_pool_and_closes_on_shutdown(self):
        app = SimpleNamespace(state=SimpleNamespace(checkpointer=None, checkpoint_status='connecting'))
        saver = object()
        calls = []
        ready = asyncio.Event()
        restored = asyncio.Event()
        stopped = asyncio.Event()
        attempts = 0

        @asynccontextmanager
        async def pool():
            calls.append('open')
            if calls.count('open') == 1:
                raise ConnectionError('secret connection string')
            try:
                yield saver
            finally:
                calls.append('close')

        async def health(value):
            nonlocal attempts
            self.assertIs(value, saver)
            attempts += 1
            if attempts == 2:
                raise ConnectionError('secret')
            if attempts >= 3:
                restored.set()

        async def plans(value):
            self.assertIs(value, app)
            ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        with patch.object(settings, 'checkpoint_db_password', 'secret'), \
             patch.object(settings, 'checkpoint_retry_interval_seconds', 0.01), \
             patch('app.agent.checkpoints.checkpoint_pool', pool), \
             patch('app.agent.checkpoints.check_checkpoint', health), \
             patch.object(app_main, '_plan_recovery_loop', plans):
            task = asyncio.create_task(app_main._checkpoint_manager(app))
            await asyncio.wait_for(ready.wait(), 2)
            await asyncio.wait_for(restored.wait(), 2)
            await asyncio.sleep(.02)
            self.assertEqual(app.state.checkpoint_status, 'available')
            self.assertIs(app.state.checkpointer, saver)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(stopped.is_set())
        self.assertEqual(calls, ['open', 'open', 'close'])
        self.assertIsNone(app.state.checkpointer)

    async def test_lifespan_starts_while_checkpoint_is_unavailable(self):
        app = SimpleNamespace(state=SimpleNamespace())
        entered = asyncio.Event()
        closed = asyncio.Event()

        @asynccontextmanager
        async def pool():
            entered.set()
            raise ConnectionError('secret')
            yield

        async def idle():
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()

        db = MagicMock()
        with patch.object(settings, 'checkpoint_db_password', 'secret'), \
             patch.object(settings, 'checkpoint_retry_interval_seconds', 1), \
             patch.object(settings, 'image_build_enabled', False), \
             patch('app.agent.checkpoints.checkpoint_pool', pool), \
             patch.object(app_main, 'SessionLocal') as factory, \
             patch.object(app_main, '_agent_recovery_loop', idle):
            factory.return_value.__enter__.return_value = db
            async with app_main.lifespan(app):
                await asyncio.wait_for(entered.wait(), 2)
                await asyncio.sleep(0)
                self.assertIsNone(app.state.checkpointer)
                self.assertEqual(app.state.checkpoint_status, 'unavailable')
            self.assertTrue(closed.is_set())

    async def test_checkpoint_health_checks_schema_and_is_read_only(self):
        from app.agent.checkpoints import check_checkpoint
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        cursor = AsyncMock()
        cursor.fetchone.return_value = {'version': len(AsyncPostgresSaver.MIGRATIONS) - 1}

        @asynccontextmanager
        async def open_cursor():
            yield cursor

        connection = MagicMock()
        connection.cursor.side_effect = open_cursor

        @asynccontextmanager
        async def open_connection():
            yield connection

        saver = SimpleNamespace(conn=SimpleNamespace(connection=open_connection))
        await check_checkpoint(saver)
        statements = [call.args[0] for call in cursor.execute.await_args_list]
        self.assertEqual(len(statements), 4)
        self.assertTrue(all(stmt.startswith('SELECT') for stmt in statements))
        cursor.fetchone.return_value = {'version': 0}
        with self.assertRaises(RuntimeError):
            await check_checkpoint(saver)

    async def test_missing_configuration_does_not_retry(self):
        app = SimpleNamespace(state=SimpleNamespace(checkpointer=None))
        with patch.object(settings, 'checkpoint_db_password', ''), \
             patch('app.agent.checkpoints.checkpoint_pool') as pool:
            await app_main._checkpoint_manager(app)
        self.assertEqual(app.state.checkpoint_status, 'disabled')
        pool.assert_not_called()


class WaitTests(unittest.TestCase):
    def test_each_dependency_can_recover_before_deadline(self):
        for failed in ('mysql', 'kubernetes', 'postgres'):
            clock = [0.]
            calls = []
            def probe(name, timeout):
                calls.append((name, timeout))
                return (False, 'Timeout') if name == failed and clock[0] == 0 else (True, '')
            names = ('mysql', failed) if failed != 'mysql' else ('mysql', 'kubernetes')
            self.assertTrue(dependency_wait.wait_for(names, budget=12, interval=5, probe=probe,
                clock=lambda: clock[0], sleep=lambda delay: clock.__setitem__(0, clock[0] + delay)))
            self.assertTrue(all(t <= (settings.dependency_kubernetes_probe_timeout_seconds if n == 'kubernetes' else 5)
                                for n, t in calls))
            self.assertEqual(clock[0], 5)

    def test_slow_kubernetes_probe_has_sufficient_budget(self):
        clock = [0.]
        calls = []
        def probe(name, timeout):
            calls.append((name, timeout))
            if name == 'kubernetes':
                clock[0] += 25
            return True, ''
        with patch.object(settings, 'dependency_kubernetes_probe_timeout_seconds', 45):
            self.assertTrue(dependency_wait.wait_for(('mysql', 'kubernetes'), budget=120, probe=probe,
                clock=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))
        self.assertEqual(calls[1], ('kubernetes', 45))
        self.assertEqual(clock[0], 25)

    def test_final_incomplete_round_preserves_previous_success_and_failure(self):
        clock = [0.]
        def probe(name, timeout):
            if name == 'kubernetes':
                clock[0] += 4
                return False, 'ApiException_403'
            if clock[0]:
                clock[0] += timeout
                raise subprocess.TimeoutExpired('redacted', timeout)
            return True, ''
        with patch('builtins.print') as output:
            self.assertFalse(dependency_wait.wait_for(('mysql', 'kubernetes'), budget=5, interval=.5,
                probe=probe, clock=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)))
        messages = str(output.call_args_list)
        self.assertIn('MySQL 本轮未确认', messages)
        self.assertIn('之前检查成功', messages)
        self.assertIn('Kubernetes API 本轮未检查，上次检查未通过：ApiException_403', messages)
        self.assertNotIn('MySQL 不可用', messages)

    def test_total_deadline_and_timeout(self):
        clock = [0.]
        def probe(name, timeout):
            clock[0] += timeout
            raise subprocess.TimeoutExpired('redacted', timeout)
        with patch('builtins.print') as output:
            self.assertFalse(dependency_wait.wait_for(('mysql', 'kubernetes'), budget=6, interval=1,
                probe=probe, clock=lambda: clock[0], sleep=lambda delay: clock.__setitem__(0, clock[0] + delay)))
        self.assertEqual(clock[0], 6)
        self.assertIn('依赖等待超时', str(output.call_args_list))
        self.assertNotIn('redacted', str(output.call_args_list))

    def test_wrapper_propagates_task_exit_and_does_not_execute_on_failure(self):
        with patch.object(dependency_wait, 'wait_for', return_value=True), patch('app.cli.main', return_value=7) as cli:
            self.assertEqual(dependency_wait.main(['entry', 'reconcile-instances']), 7)
            cli.assert_called_once_with(['reconcile-instances'])
        with patch.object(dependency_wait, 'wait_for', return_value=False), patch('app.cli.main') as cli:
            self.assertEqual(dependency_wait.main(['entry', 'recover-agent-runs']), 1)
            cli.assert_not_called()


class ToolStatusTests(unittest.TestCase):
    def test_monitoring_shows_runtime_state_and_requires_admin(self):
        from fastapi.testclient import TestClient
        from app.api.auth_dependencies import authenticated_user
        from app.main import app
        user = SimpleNamespace(id=1, roles=[SimpleNamespace(role_code='user')])
        app.dependency_overrides[authenticated_user] = lambda: user
        self.addCleanup(app.dependency_overrides.clear)
        app.state.checkpointer = None
        app.state.checkpoint_status = 'disabled'
        client = TestClient(app)
        self.assertEqual(client.get('/admin/agent/tools').status_code, 403)
        user.roles[0].role_code = 'admin'
        rows = client.get('/admin/agent/tools').json()
        write = next(row for row in rows if row['name'] == 'plan_instance_operations')
        self.assertFalse(write['enabled'])
        self.assertIn('配置缺失', write['reason'])
        self.assertTrue(next(row for row in rows if row['name'] == 'list_my_instances')['enabled'])
        internal = next(row for row in rows if row['name'] == 'create_instance')
        self.assertTrue(internal['internal'])
        self.assertTrue(internal['requires_approval'])
        app.state.checkpointer = object()
        app.state.checkpoint_status = 'available'
        rows = client.get('/admin/agent/tools').json()
        self.assertTrue(next(row for row in rows if row['name'] == 'plan_instance_operations')['enabled'])
        app.state.checkpointer = None
        app.state.checkpoint_status = 'disabled'


class DeploymentTests(unittest.TestCase):
    def test_cronjobs_keep_serviceaccount_labels_and_network_policy(self):
        from pathlib import Path
        import yaml
        base = Path(__file__).resolve().parents[2] / 'deploy/kubernetes'
        spec = {}
        for file, command in [('instance-reconciler-cronjob.yaml', 'reconcile-instances'),
                              ('agent-recovery-cronjob.yaml', 'recover-agent-runs')]:
            doc = yaml.safe_load((base / 'backend' / file).read_text(encoding='utf8'))
            self.assertEqual(doc['spec']['concurrencyPolicy'], 'Forbid')
            job = doc['spec']['jobTemplate']['spec']
            self.assertEqual(job['backoffLimit'], 1)
            self.assertEqual(job['activeDeadlineSeconds'], 420)
            template = job['template']
            pod = template['spec']
            self.assertEqual(pod['serviceAccountName'], 'mini-paas-backend')
            container = pod['containers'][0]
            self.assertEqual(container['command'], ['python', '-m', 'app.dependency_wait', command])
            sources = {list(entry.values())[0]['name'] for entry in container['envFrom']}
            self.assertTrue({'backend-config', 'backend-db-secret'} <= sources)
            spec[command] = template
        recovery = spec['recover-agent-runs']
        self.assertEqual(recovery['metadata']['labels']['app'], 'agent-recovery')
        self.assertIn('backend-checkpoint-secret',
            {entry.get('secretRef', {}).get('name') for entry in recovery['spec']['containers'][0]['envFrom']})
        policy = yaml.safe_load((base / 'PostgreSQL/network-policy.yaml').read_text(encoding='utf8'))
        allowed = policy['spec']['ingress'][0]['from']
        self.assertIn({'podSelector': {'matchLabels': {'app': 'agent-recovery'}}}, allowed)
