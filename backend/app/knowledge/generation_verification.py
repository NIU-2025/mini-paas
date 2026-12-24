"""Read-only verification primitives for a frozen knowledge index generation.

The caller must hold a write freeze for the full verification and switch; this
function alone does not make an online switch safe.
"""
from sqlalchemy import func, select
from app.models.knowledge import KnowledgeDocument as Document, KnowledgeVersion as Version, KnowledgeChunk as Chunk
from app.knowledge.qdrant_store import INDEXES


class GenerationVerificationError(ValueError):
    pass


def verify_generation(db, store, batch_size=64, *, chunks_for=None):
    if type(batch_size) is not int or not 1 <= batch_size <= 256:
        raise GenerationVerificationError('索引校验批次无效')
    if not store.search_schema():
        raise GenerationVerificationError('全文检索索引不可用')
    info = store.client.get_collection(store.name)
    for field, kind in INDEXES.items():
        schema = info.payload_schema.get(field)
        if schema is None or schema.data_type != kind:
            raise GenerationVerificationError('向量集合字段索引不完整或类型不匹配')
    total_versions = total_chunks = 0
    query = select(Document, Version).join(Version, Version.document_id == Document.id).where(
        Document.deleted_at.is_(None), Version.status.in_(('active', 'superseded'))).order_by(Version.id)
    for doc, version in db.execute(query):
        expected = version.chunk_count
        if not isinstance(expected, int) or expected <= 0:
            raise GenerationVerificationError('文档版本分块数量无效')
        chunks_query = select(Chunk).where(Chunk.version_id == version.id, Chunk.document_id == doc.id)
        count = db.scalar(chunks_query.with_only_columns(func.count(Chunk.id)))
        all_version_chunks = db.scalar(select(func.count(Chunk.id)).where(Chunk.version_id == version.id))
        if count != expected or all_version_chunks != expected:
            raise GenerationVerificationError('原始版本分块数不匹配')
        if chunks_for:
            expected, chunks_query = chunks_for(version)
        else:
            chunks_query = chunks_query.order_by(Chunk.chunk_index)
        if not expected or store.count(version.id) != expected:
            raise GenerationVerificationError('文档版本分块或向量数量不匹配')
        for start in range(0, expected, batch_size):
            rows = db.scalars(chunks_query.offset(start).limit(batch_size)).all()
            if len(rows) != min(batch_size, expected - start) or any(
                    row.chunk_index != start + offset or row.chunk_uid != getattr(row, 'qdrant_point_id', row.chunk_uid) or
                    getattr(row, 'parse_status', 'succeeded') != 'succeeded' for offset, row in enumerate(rows)):
                raise GenerationVerificationError('文档版本分块内容不完整')
            # verify checks each vector dimension and exact payload including ACL,
            # document/version/owner/scope and current-version flag.
            store.verify(doc, rows, current=doc.current_version_id == version.id)
        total_versions += 1
        total_chunks += expected
    if store.client.count(store.name, exact=True).count != total_chunks:
        raise GenerationVerificationError('向量集合存在额外或缺失的数据')
    return {'versions': total_versions, 'chunks': total_chunks}
