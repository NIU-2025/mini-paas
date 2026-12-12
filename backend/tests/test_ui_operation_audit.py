import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from fastapi import HTTPException
from app.services.ui_audit import audit_ui_operation


class UiAuditTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.info = {}
        self.db.scalars.return_value.first.return_value = None
        self.user = SimpleNamespace(id=1, username='alice', namespace_name='alice')

    def test_business_rejection_records_sanitized_blocked_audit(self):
        @audit_ui_operation('create')
        def action(body, user, db):
            raise HTTPException(status_code=409, detail='sensitive detail')
        with self.assertRaises(HTTPException):
            action(SimpleNamespace(name='demo', secret='do not save'), self.user, self.db)
        audit = self.db.add.call_args.args[0]
        self.assertEqual(audit.execution_status, 'blocked')
        self.assertEqual(audit.request_payload, {'name': 'demo'})
        self.assertEqual(audit.error_code, 'HTTP_409')
        self.assertNotIn('sensitive', audit.result_summary)
        self.assertNotIn('ui_operation_id', self.db.info)

    def test_committed_intent_followed_by_error_is_not_duplicated(self):
        self.db.scalars.return_value.first.return_value = 7
        @audit_ui_operation('start')
        def action(instance_id, user, db):
            raise HTTPException(status_code=503, detail='result unknown')
        with self.assertRaises(HTTPException):
            action(42, self.user, self.db)
        self.db.add.assert_not_called()

    def test_noop_is_audited_as_succeeded(self):
        @audit_ui_operation('stop')
        def action(instance_id, user, db):
            return {'message': 'accepted'}
        self.assertEqual(action(42, self.user, self.db), {'message': 'accepted'})
        audit = self.db.add.call_args.args[0]
        self.assertEqual(audit.execution_status, 'succeeded')
        self.assertEqual(audit.resource_id, 42)
        self.db.commit.assert_called_once()

    def test_unavailable_service_records_failed_not_blocked(self):
        @audit_ui_operation('start')
        def action(instance_id, user, db):
            raise HTTPException(status_code=503, detail='sensitive backend error')
        with self.assertRaises(HTTPException):
            action(42, self.user, self.db)
        audit = self.db.add.call_args.args[0]
        self.assertEqual(audit.execution_status, 'failed')
        self.assertEqual(audit.result_summary, '服务暂不可用')

    def test_existing_pending_operation_is_not_reported_as_completed(self):
        @audit_ui_operation('start')
        def action(instance_id, user, db):
            db.info['ui_noop_status'] = 'accepted'
            return {'message': 'accepted'}
        action(42, self.user, self.db)
        audit = self.db.add.call_args.args[0]
        self.assertEqual(audit.execution_status, 'accepted')
        self.assertIsNone(audit.finished_at)
        self.assertIn('进行中', audit.result_summary)

    def test_duplicate_observes_completed_original_under_lock(self):
        self.db.scalars.side_effect = [SimpleNamespace(first=lambda: None),
                                       SimpleNamespace(first=lambda: SimpleNamespace(execution_status='succeeded'))]
        @audit_ui_operation('start')
        def action(instance_id, user, db):
            db.info['ui_noop_status'] = 'accepted'
            db.info['ui_related_operation_id'] = 'original-op'
            return {'message': 'accepted'}
        action(42, self.user, self.db)
        audit = self.db.add.call_args.args[0]
        self.assertEqual(audit.execution_status, 'succeeded')
        self.assertEqual(audit.before_state, {'related_operation_id': 'original-op'})
        self.assertIsNotNone(audit.finished_at)
