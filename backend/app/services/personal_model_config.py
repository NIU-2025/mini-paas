"""Versioned, owner-scoped personal model metadata and encrypted credentials.

No network calls occur here. A caller must enforce the outbound connection policy
before using a returned endpoint; this module does not activate model traffic.
"""
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from ipaddress import ip_address
from urllib.parse import urlsplit
from uuid import uuid4
import re

from sqlalchemy import func, select, update
from app.core.config import settings
from app.core.model_credentials import CredentialCipher, CredentialError
from app.models import User
from app.models.model_service import PersonalModelCurrent, PersonalModelVersion

KINDS = {'llm':'openai_chat', 'reranker':'generic'}


class ModelConfigError(ValueError):
    pass


@dataclass(frozen=True)
class PersonalModelSnapshot:
    id: str
    user_id: int
    kind: str
    version: int
    protocol: str
    endpoint: str
    model_name: str
    max_output_tokens: int | None
    api_key: str = field(repr=False)


def _cipher():
    try:
        key = settings.model_service_master_key
        return CredentialCipher(key.get_secret_value() if hasattr(key, 'get_secret_value') else key)
    except CredentialError:
        raise ModelConfigError('模型密钥加密服务未配置或不可用') from None


def validate_endpoint(value):
    if (not isinstance(value, str) or len(value) > 1024 or not value or not value.isascii()
            or not value.isprintable() or re.search(r'[\\\s?#]', value)):
        raise ModelConfigError('服务地址无效')
    try:
        parsed = urlsplit(value)
        port = parsed.port
        host = parsed.hostname
    except ValueError:
        raise ModelConfigError('服务地址无效') from None
    from app.core.model_transport import trusted_destination, ModelDestinationError
    try:
        trusted = bool(trusted_destination(host or '', port or 443))
    except ModelDestinationError:
        raise ModelConfigError('服务地址策略不可用') from None
    if (parsed.scheme != 'https' or not host or port == 0 or parsed.username is not None or parsed.password is not None or
            parsed.query or parsed.fragment or (port not in (None, 443) and not trusted) or
            not re.fullmatch(r'[a-zA-Z0-9.-]+', host) or '..' in host or
            host.lower() == 'localhost' or host.lower().endswith('.localhost') or
            (host.lower().endswith(('.local','.internal','.svc','.cluster.local')) and not trusted)):
        raise ModelConfigError('服务地址必须是合法的 HTTPS 地址')
    try:
        ip = ip_address(host)
    except ValueError:
        ip = None
    if ip and (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_reserved or ip.is_multicast or
               (not ip.is_global and not trusted)):
        raise ModelConfigError('服务地址不可使用本机或保留地址')
    return value.rstrip('/')


def validate_payload(kind, payload):
    if kind not in KINDS or not isinstance(payload, dict):
        raise ModelConfigError('模型配置无效')
    allowed = {'service_name','protocol','endpoint','model_name','max_output_tokens','enabled','key_action','api_key'}
    if set(payload) - allowed:
        raise ModelConfigError('模型配置包含未知字段')
    name, model = payload.get('service_name'), payload.get('model_name')
    if any(not isinstance(value, str) or not value.strip() or len(value) > limit
           for value, limit in ((name,128),(model,128 if kind == 'llm' else 255))):
        raise ModelConfigError('服务名称或模型名称无效')
    protocol = payload.get('protocol')
    if protocol != KINDS[kind]:
        raise ModelConfigError('不支持该服务协议')
    endpoint = validate_endpoint(payload.get('endpoint'))
    enabled = payload.get('enabled')
    if type(enabled) is not bool:
        raise ModelConfigError('启用状态无效')
    output = payload.get('max_output_tokens')
    if output is not None and (kind != 'llm' or type(output) is not int or not 1 <= output <= 65536):
        raise ModelConfigError('输出 Token 上限无效')
    action = payload.get('key_action')
    if action not in ('keep','replace','clear'):
        raise ModelConfigError('密钥操作无效')
    secret = payload.get('api_key')
    if action == 'replace':
        if (not isinstance(secret,str) or not secret or len(secret) > 8192 or
                not secret.isascii() or not secret.isprintable() or secret.strip() != secret):
            raise ModelConfigError('密钥无效')
    elif secret not in (None, ''):
        raise ModelConfigError('密钥操作无效')
    if action == 'clear' and enabled:
        raise ModelConfigError('清除密钥时必须停用服务')
    return {'service_name':name.strip(), 'model_name':model.strip(), 'protocol':protocol, 'endpoint':endpoint,
            'enabled':enabled, 'max_output_tokens':output, 'key_action':action, 'api_key':secret}


def current(db, user_id, kind):
    if kind not in KINDS:
        raise ModelConfigError('模型类型无效')
    return db.scalar(select(PersonalModelVersion).join(PersonalModelCurrent,
        PersonalModelCurrent.version_id == PersonalModelVersion.id).where(
        PersonalModelCurrent.user_id == user_id, PersonalModelCurrent.kind == kind,
        PersonalModelVersion.user_id == user_id, PersonalModelVersion.kind == kind,
        PersonalModelVersion.revoked_at.is_(None)).with_for_update(read=True).execution_options(populate_existing=True))


def public_config(row, kind):
    if row is None:
        return {'kind':kind, 'configured':False, 'enabled':False, 'has_key':False}
    return {'id':row.id, 'kind':row.kind, 'version':row.version, 'service_name':row.service_name,
            'protocol':row.protocol, 'endpoint':row.endpoint, 'model_name':row.model_name,
            'max_output_tokens':row.max_output_tokens, 'enabled':row.enabled,
            'configured':bool(row.enabled and row.credential_ciphertext), 'has_key':bool(row.credential_ciphertext),
            'created_at':row.created_at}


def resolve_version(db, user_id, kind, version_id):
    """Resolve only the explicitly bound owner's unrevoked configuration version."""
    if kind not in KINDS:
        raise ModelConfigError('模型类型无效')
    user = db.scalar(select(User).where(User.id==user_id).with_for_update(read=True).execution_options(populate_existing=True))
    row = db.scalar(select(PersonalModelVersion).where(PersonalModelVersion.id==version_id,
        PersonalModelVersion.user_id==user_id,PersonalModelVersion.kind==kind,
        PersonalModelVersion.revoked_at.is_(None)).with_for_update(read=True).execution_options(populate_existing=True))
    if not user or user.status != 'active' or not row or not row.enabled or not row.credential_ciphertext:
        raise ModelConfigError('个人模型配置不可用')
    try:
        key = _cipher().decrypt(row.credential_ciphertext,owner_id=user_id,kind=kind,version=row.version)
    except CredentialError:
        raise ModelConfigError('个人模型密钥不可用') from None
    return PersonalModelSnapshot(id=row.id,user_id=user_id,kind=kind,version=row.version,protocol=row.protocol,
        endpoint=row.endpoint,model_name=row.model_name,max_output_tokens=row.max_output_tokens,api_key=key)


def resolve_current(db, user_id, kind):
    row = current(db, user_id, kind)
    if row is None:
        raise ModelConfigError('请先配置并启用个人' + ('大语言模型' if kind == 'llm' else '重排序模型'))
    return resolve_version(db, user_id, kind, row.id)


def save(db, user_id, kind, payload):
    data = validate_payload(kind, payload)
    cipher = _cipher()
    user = db.scalar(select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True))
    if not user or user.status != 'active':
        raise ModelConfigError('用户不可用')
    active = current(db,user_id,kind)
    if data['key_action'] == 'keep':
        if active and active.credential_ciphertext and active.endpoint != data['endpoint']:
            raise ModelConfigError('修改服务地址时请重新输入密钥')
        if not active or not active.credential_ciphertext:
            secret = None
        else:
            try: secret = cipher.decrypt(active.credential_ciphertext,owner_id=user_id,kind=kind,version=active.version)
            except CredentialError: raise ModelConfigError('已有密钥不可用，请重新输入') from None
    elif data['key_action'] == 'replace':
        secret = data['api_key']
    else:
        secret = None
    if data['enabled'] and not secret:
        raise ModelConfigError('启用服务前请配置密钥')
    if secret and any(secret in data[key] for key in ('service_name','model_name','endpoint')):
        raise ModelConfigError('请勿在服务名称、模型名称或地址中填写密钥')
    version = (db.scalar(select(func.max(PersonalModelVersion.version)).where(
        PersonalModelVersion.user_id == user_id,PersonalModelVersion.kind == kind)) or 0) + 1
    if data['key_action'] == 'clear' or not data['enabled']:
        db.execute(update(PersonalModelVersion).where(PersonalModelVersion.user_id==user_id,
            PersonalModelVersion.kind==kind,PersonalModelVersion.revoked_at.is_(None)).values(
                revoked_at=datetime.now(timezone.utc).replace(tzinfo=None), credential_ciphertext=None))
    token = cipher.encrypt(secret,owner_id=user_id,kind=kind,version=version) if secret else None
    row = PersonalModelVersion(id=str(uuid4()), user_id=user_id, kind=kind, version=version,
        service_name=data['service_name'], protocol=data['protocol'], endpoint=data['endpoint'], model_name=data['model_name'],
        max_output_tokens=data['max_output_tokens'], enabled=data['enabled'], credential_ciphertext=token)
    db.add(row); db.flush()
    pointer = db.get(PersonalModelCurrent,(user_id,kind))
    if pointer is None:
        db.add(PersonalModelCurrent(user_id=user_id,kind=kind,version_id=row.id))
    else:
        pointer.version_id=row.id
    db.commit()
    return public_config(row,kind)


def revoke(db,user_id,kind):
    if kind not in KINDS:
        raise ModelConfigError('模型类型无效')
    user = db.scalar(select(User).where(User.id==user_id).with_for_update().execution_options(populate_existing=True))
    if not user or user.status != 'active':
        raise ModelConfigError('用户不可用')
    db.execute(update(PersonalModelVersion).where(PersonalModelVersion.user_id==user_id,
        PersonalModelVersion.kind==kind,PersonalModelVersion.revoked_at.is_(None)).values(
            revoked_at=datetime.now(timezone.utc).replace(tzinfo=None), credential_ciphertext=None))
    pointer=db.get(PersonalModelCurrent,(user_id,kind))
    if pointer: pointer.version_id=None
    db.commit()


def expire_unused_versions(db):
    """Erase superseded keys after a grace period, unless a run can still resume."""
    from app.models.agent import AgentRun
    from app.models.model_service import AgentModelBinding
    version = PersonalModelVersion
    bound = select(AgentModelBinding.run_id).join(AgentRun, AgentRun.id == AgentModelBinding.run_id).where(
        AgentRun.finished_at.is_(None), (AgentModelBinding.llm_version_id == version.id) |
        (AgentModelBinding.reranker_version_id == version.id)).exists()
    selected = select(PersonalModelCurrent.user_id).where(PersonalModelCurrent.version_id == version.id).exists()
    cutoff = datetime.utcnow() - timedelta(hours=24)
    rows = db.scalars(select(version).where(version.revoked_at.is_(None), version.credential_ciphertext.is_not(None),
        version.created_at < cutoff, ~selected, ~bound).limit(100).with_for_update(skip_locked=True))
    for row in rows:
        row.credential_ciphertext, row.revoked_at = None, datetime.utcnow()
