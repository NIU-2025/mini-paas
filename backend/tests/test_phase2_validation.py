import unittest
from app.core.validation import normalize_email, validate_password, validate_username


class ValidationTests(unittest.TestCase):
    def test_username_rejects_invalid_reserved_or_too_long(self):
        for value in ('kube-system', 'niu-service', '-name', 'Name', 'a_b', 'a' * 64, ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_username(value)
        self.assertEqual(validate_username('niu-123'), 'niu-123')

    def test_password_length_and_whitespace(self):
        for value in ('short', ' ' * 8, 'x' * 129):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_password(value)
        self.assertEqual(validate_password('valid password'), 'valid password')

    def test_email_normalized(self):
        self.assertEqual(normalize_email(' User@Example.COM '), 'user@example.com')


if __name__ == '__main__':
    unittest.main()
