from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.auth_dependencies import authenticated_user, require_admin
from app.db.dependencies import get_db
from app.models import User, UserResourceQuota
from app.schemas.resource_quota import QuotaUpdate
from app.services.resource_quota_service import QuotaError, lock_user_quota, serialize_user_quota, update_user_quota

router = APIRouter()


def _quota(db, user_id):
    q = db.scalars(select(UserResourceQuota).where(UserResourceQuota.user_id == user_id)).first()
    if q is None:
        raise HTTPException(status_code=404, detail='用户配额不存在')
    return q


@router.get('/users/me/resource-quota')
def my_quota(user: User = Depends(authenticated_user), db: Session = Depends(get_db)):
    return serialize_user_quota(_quota(db, user.id))


@router.get('/admin/users/{user_id}/resource-quota')
def admin_quota(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail='用户不存在')
    return {'user_id': user.id, 'username': user.username, **serialize_user_quota(_quota(db, user_id))}


@router.patch('/admin/users/{user_id}/resource-quota')
def change_quota(user_id: int, body: QuotaUpdate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail='用户不存在')
    try:
        quota = lock_user_quota(db, user_id)
        update_user_quota(quota, body.cpu_quota_millicores, body.memory_quota_mib, body.storage_quota_gib)
        db.commit()
    except QuotaError as error:
        db.rollback()
        raise HTTPException(status_code=404 if error.code == 'resource_quota_missing' else 409,
                            detail={'code': error.code, 'message': error.message}) from None
    return {'user_id': user.id, 'username': user.username, **serialize_user_quota(quota)}
