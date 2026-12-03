import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from fastapi import HTTPException
from app.api.auth import login
from app.schemas.auth import LoginRequest
from app.core.security import hash_password


class LoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashed = hash_password('valid-pass')

    def setUp(self):
        self.db = Mock()
        self.user = SimpleNamespace(id=1, username='alice', email='a@example.com', status='active',
            email_verified_at=object(), password_hash=self.hashed, token_version=0,
            roles=[SimpleNamespace(role_code='user')], namespace_name='alice', namespace_status='pending', created_at=None)
        self.db.scalars.return_value.first.return_value = self.user

    def test_login_accepts_valid_password(self):
        with patch('app.core.security.settings.jwt_secret_key', 'test-key-' * 8):
            result = login(LoginRequest(account='alice', password='valid-pass'), self.db)
        self.assertEqual(result['user']['username'], 'alice')
        self.assertEqual(result['token_type'], 'bearer')

    def test_invalid_password_or_disabled_user_is_rejected(self):
        for password, status in [('wrong-pass', 'active'), ('valid-pass', 'disabled')]:
            self.user.status = status
            with self.subTest(status=status), self.assertRaises(HTTPException) as error:
                login(LoginRequest(account='alice', password=password), self.db)
            self.assertEqual(error.exception.status_code, 401)
