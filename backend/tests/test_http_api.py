import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
from app.core.security import create_access_token
from app.db.dependencies import get_db
from app.main import app


class HttpApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.db = Mock()
        app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(app.dependency_overrides.clear)

    def test_validation_error_does_not_echo_password(self):
        response = self.client.post('/auth/register', json={
            'username': 'ALICE', 'email': 'a@example.com', 'code': '123456', 'password': 'badpwd'})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('badpwd', response.text)
        self.assertNotIn('123456', response.text)

    def test_unauthenticated_and_user_forbidden(self):
        self.assertEqual(self.client.get('/users/me').status_code, 401)
        self.db.get.return_value = SimpleNamespace(id=1, status='active', email_verified_at=object(),
                                                   token_version=0, roles=[SimpleNamespace(role_code='user')])
        with patch('app.core.security.settings.jwt_secret_key', 'test-key-' * 8):
            token = create_access_token(1, 0)
            response = self.client.get('/admin/users', headers={'Authorization': 'Bearer ' + token})
        self.assertEqual(response.status_code, 403)
