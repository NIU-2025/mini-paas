import hashlib
import hmac
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash
from app.core.config import settings

_password_hash = PasswordHash.recommended()


def _secret(value: str) -> str:
    if len(value) < 32 or value.startswith('REPLACE_'):
        raise RuntimeError('认证密钥未配置或长度不足（至少 32 个字符）')
    return value


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    return _password_hash.verify(password, encoded)


def create_access_token(user_id: int, version: int) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({'sub': str(user_id), 'ver': version, 'iat': now,
                       'exp': now + timedelta(minutes=settings.access_token_expire_minutes)},
                      _secret(settings.jwt_secret_key), algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, _secret(settings.jwt_secret_key), algorithms=[settings.jwt_algorithm],
                      options={'require': ['sub', 'iat', 'exp', 'ver']})


def hash_code(email: str, purpose: str, code: str) -> str:
    message = f'{email}\0{purpose}\0{code}'.encode()
    return hmac.new(_secret(settings.email_code_pepper).encode(), message, hashlib.sha256).hexdigest()
