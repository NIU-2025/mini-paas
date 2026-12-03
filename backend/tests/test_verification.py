import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
from app.models import EmailVerificationCode
from app.services.verification_service import send_code, verify_record
from app.core.security import hash_code


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.secret = patch('app.core.security.settings.email_code_pepper', 'pepper-' * 8)
        self.secret.start()
        self.addCleanup(self.secret.stop)
        self.now = datetime(2026, 1, 1)
        self.record = EmailVerificationCode(email='user@example.com', purpose='register',
            code_hash=hash_code('user@example.com', 'register', '123456'),
            expires_at=self.now + timedelta(minutes=5), attempts=0)

    def test_correct_code_consumes_record(self):
        self.assertTrue(verify_record(self.record, 'user@example.com', 'register', '123456', self.now))
        self.assertEqual(self.record.consumed_at, self.now)
        self.assertFalse(verify_record(self.record, 'user@example.com', 'register', '123456', self.now))

    def test_wrong_code_exhausts_attempts(self):
        for _ in range(5):
            self.assertFalse(verify_record(self.record, 'user@example.com', 'register', '000000', self.now))
        self.assertEqual(self.record.attempts, 5)
        self.assertFalse(verify_record(self.record, 'user@example.com', 'register', '123456', self.now))

    def test_expired_and_other_purpose_are_rejected(self):
        self.assertFalse(verify_record(self.record, 'user@example.com', 'reset_password', '123456', self.now))
        self.assertFalse(verify_record(self.record, 'user@example.com', 'register', '123456', self.now + timedelta(minutes=5)))

    def test_hourly_limit_prevents_sending(self):
        db = MagicMock()
        connection = db.get_bind.return_value.connect.return_value.__enter__.return_value
        connection.execute.return_value.scalar.return_value = 1
        db.scalar.side_effect = [5, None, 0]
        with patch('app.services.verification_service.Session') as session, \
             patch('app.services.verification_service.send_verification_email') as sender:
            session.return_value.__enter__.return_value = db
            send_code(db, 'user@example.com', 'register', '127.0.0.1')
        sender.assert_not_called()
        db.add.assert_not_called()

    def test_cooldown_prevents_sending(self):
        db = MagicMock()
        connection = db.get_bind.return_value.connect.return_value.__enter__.return_value
        connection.execute.return_value.scalar.return_value = 1
        db.scalar.side_effect = [1, self.now - timedelta(seconds=30), 0]
        with patch('app.services.verification_service.utcnow', return_value=self.now), \
             patch('app.services.verification_service.Session') as session, \
             patch('app.services.verification_service.send_verification_email') as sender:
            session.return_value.__enter__.return_value = db
            send_code(db, 'user@example.com', 'register', '127.0.0.1')
        sender.assert_not_called()
        db.add.assert_not_called()

    def test_unknown_reset_email_is_recorded_but_not_sent(self):
        db = MagicMock()
        connection = db.get_bind.return_value.connect.return_value.__enter__.return_value
        connection.execute.return_value.scalar.return_value = 1
        db.scalar.side_effect = [0, None, 0, None]
        with patch('app.services.verification_service.utcnow', return_value=self.now), \
             patch('app.services.verification_service.Session') as session, \
             patch('app.services.verification_service.send_verification_email') as sender:
            session.return_value.__enter__.return_value = db
            send_code(db, 'user@example.com', 'reset_password', '127.0.0.1')
        sender.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].consumed_at, self.now)
        connection.commit.assert_called_once()
