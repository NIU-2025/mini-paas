import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
from fastapi import HTTPException
from app.api.auth import register, reset_password
from app.core.security import hash_code
from app.models import EmailVerificationCode, Role, UserResourceQuota
from app.schemas.auth import RegisterRequest, ResetRequest


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        secret = patch('app.core.security.settings.email_code_pepper', 'pepper-' * 8)
        secret.start()
        self.addCleanup(secret.stop)
        self.db = Mock()
        self.now = datetime(2026, 1, 1)
        self.record = EmailVerificationCode(email='a@example.com', purpose='register',
            code_hash=hash_code('a@example.com', 'register', '123456'), expires_at=self.now + timedelta(minutes=5), attempts=0)

    @patch('app.api.auth.provision_user_namespace', return_value=False)
    @patch('app.api.auth.utcnow', return_value=datetime(2026, 1, 1))
    @patch('app.api.auth.latest_code_for_update')
    def test_registration_commits_user_before_namespace_failure(self, latest, now, provision):
        latest.return_value = self.record
        self.db.scalar.return_value = Role(role_code='user', role_name='普通用户')
        body = RegisterRequest(username='alice', email='a@example.com', code='123456', password='valid-pass')
        register(body, self.db)
        self.assertEqual(self.db.add.call_count, 2)
        self.assertIsInstance(self.db.add.call_args_list[1].args[0], UserResourceQuota)
        self.db.commit.assert_called()
        self.db.delete.assert_not_called()

    @patch('app.api.auth.utcnow', return_value=datetime(2026, 1, 1))
    @patch('app.api.auth.latest_code_for_update')
    def test_bad_code_records_failure(self, latest, now):
        latest.return_value = self.record
        body = RegisterRequest(username='alice', email='a@example.com', code='000000', password='valid-pass')
        with self.assertRaises(HTTPException):
            register(body, self.db)
        self.assertEqual(self.record.attempts, 1)
        self.db.commit.assert_called_once()

    @patch('app.api.auth.utcnow', return_value=datetime(2026, 1, 1))
    @patch('app.api.auth.latest_code_for_update')
    def test_password_reset_revokes_old_tokens(self, latest, now):
        self.record.purpose = 'reset_password'
        self.record.code_hash = hash_code('a@example.com', 'reset_password', '123456')
        latest.return_value = self.record
        user = SimpleNamespace(password_hash='old', token_version=2)
        self.db.scalars.return_value.first.return_value = user
        reset_password(ResetRequest(email='a@example.com', code='123456', new_password='new-password'), self.db)
        self.assertEqual(user.token_version, 3)
        self.assertNotEqual(user.password_hash, 'old')
        self.assertEqual(self.record.consumed_at, self.now)
