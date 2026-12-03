import re

_USERNAME = re.compile(r'^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$')
RESERVED_USERNAMES = frozenset({
    'default', 'kube-system', 'kube-public', 'kube-node-lease',
    'niu-service', 'local-path-storage',
})


def validate_username(value: str) -> str:
    if not 1 <= len(value) <= 63 or not _USERNAME.fullmatch(value) or value in RESERVED_USERNAMES:
        raise ValueError('用户名格式无效或名称已保留')
    return value


def validate_password(value: str) -> str:
    if not 8 <= len(value) <= 128 or not value.strip():
        raise ValueError('密码长度须为 8 至 128 个字符且不能全为空白')
    return value


def normalize_email(value: str) -> str:
    return value.strip().lower()
