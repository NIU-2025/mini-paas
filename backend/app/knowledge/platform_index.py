"""Resolve platform credentials only together with their collection."""
from contextlib import contextmanager
from fastapi import HTTPException
from sqlalchemy import select
from app.core.config import settings
from app.core.model_credentials import CredentialError
from app.db.session import SessionLocal
from app.models.embedding import Generation, IndexControl
from app.services.personal_model_config import _cipher, ModelConfigError
from .identity import identity, check_index
from .errors import IngestionError


def control(db, *, exclusive=False):
    state = db.scalar(select(IndexControl).where(IndexControl.id == 1)
                      .with_for_update(read=not exclusive).execution_options(populate_existing=True))
    if not state:
        raise IngestionError('index_control', '索引控制表未初始化，请检查数据库迁移')
    return state


def permit_write(db):
    if control(db).frozen:
        raise HTTPException(409, '向量索引正在对齐和校验，知识库暂时停止写入，请稍后重试')


def seal(row, secret):
    row.credential = _cipher().encrypt(secret, owner_id=row.id, kind='embedding', version=row.key_version)


def config_for(row):
    try:
        key = _cipher().decrypt(row.credential, owner_id=row.id, kind='embedding', version=row.key_version)
    except (CredentialError, ModelConfigError):
        raise IngestionError('embedding_key', '平台向量密钥不可用，请检查主密钥或重新配置') from None
    cfg = settings.model_copy(update=dict(embedding_api_base_url=row.endpoint, embedding_model=row.model,
        embedding_revision=row.revision, embedding_dimensions=row.dimensions, embedding_api_key=key,
        embedding_chunk_limit=row.chunk_limit, qdrant_collection=row.collection))
    if identity(cfg) != row.identity:
        raise IngestionError('index_identity', '向量模型身份与索引代际不符')
    return cfg


def active_config(db, state):
    if not state.active_id:
        # Before explicit adoption, only the already registered legacy index may serve.
        cfg = settings.model_copy()
    else:
        row = db.scalar(select(Generation).where(Generation.id == state.active_id)
                        .with_for_update(read=True).execution_options(populate_existing=True))
        if not row or row.status != 'active':
            raise IngestionError('index_generation', '平台向量索引未就绪')
        cfg = config_for(row)
    check_index(db, cfg)
    return cfg


@contextmanager
def read_generation():
    # Retrieval deliberately rolls its authorization transaction back several
    # times. An independent shared lock pins the pointer until those reads finish.
    with SessionLocal.begin() as guard:
        yield active_config(guard, control(guard))
