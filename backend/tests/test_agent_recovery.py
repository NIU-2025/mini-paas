import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from app.agent.recovery import claim_resume
from app.agent.runs import utcnow

class RecoveryLeaseTests(unittest.TestCase):
    def test_claim_requires_pending_status_and_expired_lease(self):
        db = MagicMock()
        run = SimpleNamespace(status='awaiting_approval', lease_until=None, execution_epoch=0)
        db.scalars.return_value.first.return_value = run
        self.assertIsNone(claim_resume(db, 'r', 'owner', 30))
        run.status = 'resume_pending'
        run.lease_until = utcnow() + timedelta(seconds=30)
        self.assertIsNone(claim_resume(db, 'r', 'owner', 30))
        run.lease_until = utcnow() - timedelta(seconds=1)
        self.assertEqual(claim_resume(db, 'r', 'owner', 30), 1)
        self.assertEqual(run.lease_owner, 'owner')
        self.assertGreater(run.lease_until, utcnow())

    def test_wait_duration_is_counted_once(self):
        from app.agent.recovery import stop_approval_wait
        run = SimpleNamespace(approval_wait_started_at=utcnow() - timedelta(seconds=5), approval_wait_ms=100)
        stop_approval_wait(run)
        self.assertGreaterEqual(run.approval_wait_ms, 5100)
        first = run.approval_wait_ms
        stop_approval_wait(run)
        self.assertEqual(run.approval_wait_ms, first)

    def test_snapshot_requires_matching_operation_on_every_resume(self):
        from app.agent.recovery import validate_recovery_snapshot
        snapshot = SimpleNamespace(values={'operation_id': 'other'}, tasks=[])
        with self.assertRaises(RuntimeError):
            validate_recovery_snapshot(snapshot, 'expected')
        snapshot.values = {'operation_id': 'expected'}
        snapshot.tasks = [SimpleNamespace(interrupts=[SimpleNamespace(value='expected')])]
        with self.assertRaises(RuntimeError):
            validate_recovery_snapshot(snapshot, 'expected')
        snapshot.tasks[0].interrupts[0].value = {'operation_id': 'expected'}
        self.assertEqual(len(validate_recovery_snapshot(snapshot, 'expected')), 1)

class ApprovalTransactionTests(unittest.IsolatedAsyncioTestCase):
    async def test_mysql_read_transaction_closed_before_checkpoint_read(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from app.api.agent import decide, OperationDecision
        db = MagicMock()
        db.scalars.return_value.first.return_value = SimpleNamespace(run_id='run-1', approval_status='pending')
        db.get.side_effect = [SimpleNamespace(graph_version='phase2-v1'), SimpleNamespace(status='resume_pending', approval_wait_started_at=None)]
        saver = object()
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(checkpointer=saver)))
        async def read_state(config):
            db.rollback.assert_called_once()
            self.assertEqual(config['configurable']['thread_id'], 'run-1')
            return SimpleNamespace(values={'operation_id': 'op-1'}, tasks=[
                SimpleNamespace(interrupts=[SimpleNamespace(value={'operation_id': 'op-1'})])])
        graph = SimpleNamespace(aget_state=read_state)
        with patch('app.agent.graph.build_graph', return_value=graph), \
             patch('app.services.operation_service.decide_operation', return_value=SimpleNamespace(run_id='run-1')) as decision, \
             patch('app.agent.recovery.start_resume'):
            result = await decide('op-1', OperationDecision(decision='approved'), request,
                                  SimpleNamespace(id=7), db)
        decision.assert_called_once_with(db, 7, 'op-1', 'approved')
        db.commit.assert_called_once()
        self.assertEqual(result['run_id'], 'run-1')

    async def test_duplicate_decision_returns_terminal_status_without_resuming(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from app.api.agent import decide, OperationDecision
        db = MagicMock()
        db.scalars.return_value.first.return_value = SimpleNamespace(run_id='run-1', approval_status='approved')
        db.get.side_effect = [SimpleNamespace(graph_version='phase2-v1'),
                              SimpleNamespace(status='succeeded', approval_wait_started_at=None)]
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(checkpointer=None)))
        with patch('app.agent.graph.build_graph') as build, \
             patch('app.services.operation_service.decide_operation', return_value=SimpleNamespace(run_id='run-1')), \
             patch('app.agent.recovery.start_resume') as resume:
            result = await decide('op-1', OperationDecision(decision='approved'), request, SimpleNamespace(id=7), db)
        self.assertEqual(result['status'], 'succeeded')
        build.assert_not_called()
        resume.assert_not_called()

    async def test_background_recovery_consumes_exception_without_secret(self):
        import asyncio
        from unittest.mock import patch
        from app.agent.recovery import start_resume
        async def failed(*args):
            raise RuntimeError('sensitive connection string')
        with patch('app.agent.recovery.resume_run', failed):
            with self.assertLogs('app.agent.recovery', level='WARNING') as logs:
                task = start_resume('run-1', object())
                await asyncio.wait({task})
                await asyncio.sleep(0)
        self.assertIn('RuntimeError', ''.join(logs.output))
        self.assertNotIn('sensitive connection string', ''.join(logs.output))
