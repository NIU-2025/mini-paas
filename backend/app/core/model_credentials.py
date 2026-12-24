"""Authenticated encryption for model credentials; caller owns key provisioning.

The key is deliberately not loaded from process settings here. This module does
not activate any configuration endpoint or alter the existing model resolution.
"""
import base64
import binascii
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class CredentialError(ValueError):
    """A credential cannot be safely stored or read."""


def _context(owner_id, kind, version):
    if type(owner_id) is not int or owner_id <= 0 or kind not in ('llm', 'reranker', 'embedding'):
        raise CredentialError('invalid credential context')
    if type(version) is not int or version <= 0:
        raise CredentialError('invalid credential context')
    return json.dumps(['mini-paas-model-key', 1, owner_id, kind, version],
                      separators=(',', ':')).encode('utf-8')


class CredentialCipher:
    def __init__(self, key):
        try:
            if not isinstance(key, str):
                raise ValueError
            raw = base64.b64decode(key.encode('ascii'), altchars=b'-_', validate=True)
            if len(raw) != 32:
                raise ValueError
        except (ValueError, UnicodeError, binascii.Error):
            raise CredentialError('credential encryption key is missing or invalid') from None
        self._cipher = AESGCM(raw)

    def encrypt(self, secret, *, owner_id, kind, version):
        context = _context(owner_id, kind, version)
        if not isinstance(secret, str) or not secret or len(secret.encode('utf-8')) > 8192:
            raise CredentialError('invalid credential')
        nonce = os.urandom(12)
        encrypted = self._cipher.encrypt(nonce, secret.encode('utf-8'), context)
        return base64.urlsafe_b64encode(nonce + encrypted).decode('ascii')

    def decrypt(self, token, *, owner_id, kind, version):
        context = _context(owner_id, kind, version)
        try:
            if not isinstance(token, str):
                raise ValueError
            raw = base64.b64decode(token.encode('ascii'), altchars=b'-_', validate=True)
            if len(raw) < 29:
                raise ValueError
            return self._cipher.decrypt(raw[:12], raw[12:], context).decode('utf-8')
        except (ValueError, UnicodeError, binascii.Error, InvalidTag):
            raise CredentialError('credential unavailable') from None
