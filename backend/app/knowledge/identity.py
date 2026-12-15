from hashlib import sha256
from urllib.parse import urlsplit

from sqlalchemy import select
from app.models.knowledge import KnowledgeIndex
from app.core.config import settings
from .errors import IngestionError


def identity():
    url = urlsplit(settings.embedding_api_base_url)
    provider = f'{url.hostname}:{url.port}{url.path.rstrip("/")}'
    return sha256(f'{provider}|{settings.embedding_model}|{settings.embedding_revision}|{settings.embedding_dimensions}'.encode()).hexdigest()


def check_index(db):
    row = db.scalar(select(KnowledgeIndex).where(KnowledgeIndex.collection_name == settings.qdrant_collection))
    if not row or not row.ready or row.identity != identity():
        raise IngestionError('index_identity', '向量集合尚未登记或向量模型已变化，请管理员检查索引代际')
