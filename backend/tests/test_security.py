import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import jwt
from app.core import security


class SecurityTests(unittest.TestCase):
    def test_password_hash_and_verify(self):
        hashed = security.hash_password('valid password')
        self.assertNotIn('valid password', hashed)
        self.assertTrue(security.verify_password('valid password', hashed))
        self.assertFalse(security.verify_password('wrong password', hashed))

    def test_jwt_valid_and_invalid(self):
        with patch.object(security.settings, 'jwt_secret_key', 'test-key-' * 8):
            token = security.create_access_token(7, 3)
            self.assertEqual(security.decode_access_token(token)['sub'], '7')
            expired = jwt.encode({'sub': '7', 'ver': 3, 'iat': datetime.now(timezone.utc) - timedelta(minutes=2),
                                  'exp': datetime.now(timezone.utc) - timedelta(minutes=1)}, 'test-key-' * 8, algorithm='HS256')
            with self.assertRaises(jwt.InvalidTokenError):
                security.decode_access_token(expired)
            with self.assertRaises(jwt.InvalidTokenError):
                security.decode_access_token(token + 'corrupt')

    def test_code_hash_is_keyed_and_purpose_bound(self):
        with patch.object(security.settings, 'email_code_pepper', 'test-pepper-' * 5):
            first = security.hash_code('user@example.com', 'register', '123456')
            self.assertNotEqual(first, security.hash_code('user@example.com', 'reset_password', '123456'))
            self.assertNotIn('123456', first)


if __name__ == '__main__':
    unittest.main()
