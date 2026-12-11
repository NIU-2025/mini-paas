import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from app.agent.runs import begin_run, finish_run, recover_stale_runs, RunConflict


class AgentRunTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.conversation = SimpleNamespace(id='conversation-1', user_id=1, active_run_id=None, status='active')
        self.db.scalars.return_value.first.side_effect = [self.conversation, None]
        self.db.scalar.return_value = 0

    def test_run_locks_conversation_and_persists_message(self):
        run, created = begin_run(self.db, 1, 'conversation-1', 'request-1', 'hello', 'model', 'version')
        self.assertTrue(created)
        self.assertEqual(run.id, self.conversation.active_run_id)
        self.assertEqual(run.user_id, 1)
        self.assertEqual(self.db.add.call_count, 2)
        self.db.commit.assert_called_once()

    def test_active_run_prevents_new_request(self):
        self.conversation.active_run_id = 'other-run'
        with self.assertRaises(RunConflict):
            begin_run(self.db, 1, 'conversation-1', 'request-1', 'hello', 'model', 'version')
        self.db.add.assert_not_called()

    def test_retried_request_does_not_create_duplicate(self):
        previous = SimpleNamespace(id='old-run', conversation_id='conversation-1')
        self.db.scalars.return_value.first.side_effect = [self.conversation, previous]
        run, created = begin_run(self.db, 1, 'conversation-1', 'request-1', 'hello', 'model', 'version')
        self.assertFalse(created)
        self.assertIs(run, previous)
        self.db.add.assert_not_called()

    def test_finish_does_not_unlock_a_different_run(self):
        self.conversation.active_run_id = 'new-run'
        run = SimpleNamespace(id='old-run')
        self.db.scalars.return_value.first.side_effect = [self.conversation, run]
        self.assertFalse(finish_run(self.db, 1, 'conversation-1', 'old-run', 'failed'))
        self.assertEqual(self.conversation.active_run_id, 'new-run')

    def test_recovery_does_not_touch_live_runs(self):
        self.db.execute.return_value.all.return_value = []
        self.assertEqual(recover_stale_runs(self.db, timeout_seconds=120), 0)
        self.db.add.assert_not_called()
