from hashlib import sha256
from urllib.parse import urlsplit

from sqlalchemy import select
from app.models.knowledge import KnowledgeIndex
from app.core.config import settings
from .errors import IngestionError


def identity(config=None):
    """Identify the embedding space described by an explicit configuration snapshot."""
    config = settings if config is None else config
    url = urlsplit(config.embedding_api_base_url)
    provider = f'{url.hostname}:{url.port}{url.path.rstrip("/")}'
    return sha256(f'{provider}|{config.embedding_model}|{config.embedding_revision}|{config.embedding_dimensions}'.encode()).hexdigest()


def check_index(db, config=None):
    config = settings if config is None else config
    row = db.scalar(select(KnowledgeIndex).where(KnowledgeIndex.collection_name == config.qdrant_collection))
    if not row or not row.ready or row.identity != identity(config):
        raise IngestionError('index_identity', '向量集合尚未登记或向量模型已变化，请管理员检查索引代际')
