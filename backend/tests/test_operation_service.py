import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.agent.runs import utcnow
from app.services.operation_service import approved_operation_for_execution, decide_operation, payload_hash, OperationConflict


class OperationServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.run = SimpleNamespace(id='run', user_id=1, conversation_id='conversation', status='awaiting_approval')
        self.operation = SimpleNamespace(run_id='run', operation_id='op', actor_user_id=1,
            approval_status='pending', expires_at=utcnow() + timedelta(minutes=5), request_payload={'instance_id': 1})
        self.operation.payload_hash = payload_hash(self.operation.request_payload)
        self.conversation = SimpleNamespace(active_run_id='run')
        self.db.get.return_value = self.run
        self.db.scalars.side_effect = [SimpleNamespace(first=lambda item=item: item) for item in
                                       (self.operation, self.conversation, self.run, self.operation)]

    def test_approval_transitions_the_original_run(self):
        operation = decide_operation(self.db, 1, 'op', 'approved')
        self.assertEqual(operation.approval_status, 'approved')
        self.assertEqual(operation.approved_by_user_id, 1)
        self.assertEqual(self.run.status, 'resume_pending')

    def test_changed_snapshot_is_rejected(self):
        self.operation.request_payload = {'instance_id': 2}
        with self.assertRaises(OperationConflict):
            decide_operation(self.db, 1, 'op', 'approved')
        self.assertEqual(self.run.status, 'awaiting_approval')

    def test_expired_approval_is_rejected(self):
        self.operation.expires_at = utcnow() - timedelta(seconds=1)
        with self.assertRaises(OperationConflict):
            decide_operation(self.db, 1, 'op', 'approved')

    def test_execution_rejects_unapproved_or_modified_operation(self):
        self.db.scalars.side_effect = None
        self.db.scalars.return_value.first.return_value = self.operation
        with self.assertRaises(OperationConflict):
            approved_operation_for_execution(self.db, 1, 'op')
        self.operation.approval_status = 'approved'
        self.operation.approved_by_user_id = 1
        self.operation.request_payload = {'instance_id': 2}
        with self.assertRaises(OperationConflict):
            approved_operation_for_execution(self.db, 1, 'op')
