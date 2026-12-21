from fastapi import HTTPException
from sqlalchemy import select
from app.models.knowledge import KnowledgeDocument as Document


def admin(user):
    return any(role.role_code == 'admin' for role in user.roles)

# 检查用户是否可以访问某个文档
def visible(user, include_deleted=False):
    query = select(Document)
    if not include_deleted:
        query = query.where(Document.deleted_at.is_(None))
    if not admin(user):
        query = query.where(Document.visibility_scope == 'user', Document.owner_user_id == user.id)
    return query

# 要求用户必须可以访问某个文档
def require_document(db, user, doc_id, *, lock=False, include_deleted=False):
    query = visible(user, include_deleted).where(Document.id == doc_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    doc = db.scalar(query)
    if doc is None:
        raise HTTPException(404, '文档不存在或无权访问')
    return doc
