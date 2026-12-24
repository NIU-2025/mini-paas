import base64
import unittest

from app.core.model_credentials import CredentialCipher, CredentialError


class CredentialCipherTests(unittest.TestCase):
    def setUp(self):
        self.cipher = CredentialCipher(base64.urlsafe_b64encode(b'x' * 32).decode('ascii'))

    def test_authenticated_encryption_is_bound_to_owner_kind_and_version(self):
        context = {'owner_id': 1, 'kind': 'llm', 'version': 1}
        encrypted = self.cipher.encrypt('test-secret', **context)
        self.assertNotIn('test-secret', encrypted)
        self.assertEqual(self.cipher.decrypt(encrypted, **context), 'test-secret')
        for altered in ({**context, 'owner_id': 2}, {**context, 'kind': 'reranker'},
                        {**context, 'version': 2}):
            with self.assertRaises(CredentialError):
                self.cipher.decrypt(encrypted, **altered)

    def test_ciphertext_tampering_and_invalid_master_key_fail_closed(self):
        context = {'owner_id': 1, 'kind': 'llm', 'version': 1}
        token = self.cipher.encrypt('test-secret', **context)
        raw = bytearray(base64.urlsafe_b64decode(token))
        raw[-1] ^= 1
        with self.assertRaises(CredentialError):
            self.cipher.decrypt(base64.urlsafe_b64encode(raw).decode('ascii'), **context)
        with self.assertRaises(CredentialError):
            CredentialCipher('invalid')
