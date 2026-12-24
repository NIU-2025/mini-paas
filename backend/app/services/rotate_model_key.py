"""Offline master-key rotation. Stop API, recovery and workers before use."""
import os
from sqlalchemy import select
from app.core.config import settings
from app.core.model_credentials import CredentialCipher
from app.db.session import SessionLocal
from app.models.embedding import Generation
from app.models.model_service import PersonalModelVersion


def rotate(db, old, new):
    total = 0
    for model, column in ((PersonalModelVersion, PersonalModelVersion.credential_ciphertext),
                          (Generation, Generation.credential)):
        for row in db.scalars(select(model).where(column.is_not(None)).with_for_update()):
            if model is Generation:
                context = dict(owner_id=row.id, kind='embedding', version=row.key_version)
            else:
                context = dict(owner_id=row.user_id, kind=row.kind, version=row.version)
            value = old.decrypt(getattr(row, column.key), **context)
            token = new.encrypt(value, **context)
            if new.decrypt(token, **context) != value:
                raise ValueError('model credential verification failed')
            setattr(row, column.key, token)
            total += 1
    return total


if __name__ == '__main__':
    try:
        old = CredentialCipher(settings.model_service_master_key.get_secret_value())
        new = CredentialCipher(os.environ.pop('NEW_MODEL_SERVICE_MASTER_KEY'))
        with SessionLocal.begin() as db:
            count = rotate(db, old, new)
    except Exception:
        raise SystemExit('主密钥轮换未确认完成，请检查备份和数据库事务状态') from None
    print('已轮换模型凭据数量', count)
