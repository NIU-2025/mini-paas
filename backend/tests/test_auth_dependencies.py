import unittest
from unittest.mock import Mock, patch
from fastapi import HTTPException
from app.core.security import create_access_token
from app.api.auth_dependencies import authenticated_user, require_admin


class AuthDependencyTests(unittest.TestCase):
    def setUp(self):
        self.secret = patch('app.core.security.settings.jwt_secret_key', 'test-key-' * 8)
        self.secret.start()
        self.addCleanup(self.secret.stop)
        self.db = Mock()
        self.user = Mock(id=7, status='active', email_verified_at=object(), token_version=3)
        self.user.roles = [Mock(role_code='user')]
        self.db.get.return_value = self.user
        self.token = create_access_token(7, 3)

    def test_active_user_can_authenticate(self):
        self.assertIs(authenticated_user(self.token, self.db), self.user)

    def test_disabled_or_old_token_is_rejected(self):
        for status, version in [('disabled', 3), ('active', 4)]:
            self.user.status, self.user.token_version = status, version
            with self.subTest(status=status, version=version), self.assertRaises(HTTPException) as error:
                authenticated_user(self.token, self.db)
            self.assertEqual(error.exception.status_code, 401)

    def test_user_is_forbidden_from_admin_api(self):
        with self.assertRaises(HTTPException) as error:
            require_admin(self.user)
        self.assertEqual(error.exception.status_code, 403)
