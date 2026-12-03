from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload
from app.api.auth_dependencies import authenticated_user, require_admin
from app.db.dependencies import get_db
from app.core.security import hash_password, verify_password
from app.models import Role, User
from app.schemas.admin import PasswordUpdate, RoleUpdate, StatusUpdate
from app.services.namespace_service import provision_user_namespace

router = APIRouter()


def user_info(user: User) -> dict:
    return {'id': user.id, 'username': user.username, 'email': user.email,
            'roles': [role.role_code for role in user.roles], 'status': user.status,
            'namespace_name': user.namespace_name, 'namespace_status': user.namespace_status,
            'created_at': user.created_at}


@router.get('/users/me')
def current_user(user: User = Depends(authenticated_user)):
    return user_info(user)


@router.post('/users/me/password')
def change_password(body: PasswordUpdate, user: User = Depends(authenticated_user),
                    db: Session = Depends(get_db)):
    # Lock and re-read to avoid concurrent password changes overwriting each other.
    locked = db.get(User, user.id, with_for_update=True)
    if locked is None or locked.status != 'active' or not verify_password(body.current_password, locked.password_hash):
        raise HTTPException(status_code=400, detail='当前密码不正确')
    locked.password_hash = hash_password(body.new_password)
    locked.token_version += 1
    db.commit()
    return {'message': '密码已修改，请重新登录'}


@router.get('/admin/users')
def list_users(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
               admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    total = db.scalar(select(func.count()).select_from(User))
    users = db.scalars(select(User).options(selectinload(User.roles)).order_by(User.id)
                       .offset((page - 1) * page_size).limit(page_size)).all()
    return {'items': [user_info(user) for user in users], 'total': total, 'page': page, 'page_size': page_size}


@router.patch('/admin/users/{user_id}/status')
def set_user_status(user_id: int, body: StatusUpdate, admin: User = Depends(require_admin),
                    db: Session = Depends(get_db)):
    user = db.get(User, user_id, with_for_update=True)
    if not user:
        raise HTTPException(status_code=404, detail='用户不存在')
    user.status = body.status
    user.token_version += 1
    db.commit()
    return user_info(user)


@router.put('/admin/users/{user_id}/roles')
def set_user_roles(user_id: int, body: RoleUpdate, admin: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    codes = set(body.roles)
    if len(codes) != len(body.roles):
        raise HTTPException(status_code=422, detail='角色重复')
    user = db.get(User, user_id, with_for_update=True)
    if user is None:
        raise HTTPException(status_code=404, detail='用户不存在')
    roles = list(db.scalars(select(Role).where(Role.role_code.in_(codes))).all())
    if len(roles) != len(codes):
        raise HTTPException(status_code=422, detail='角色不存在')
    user.roles = roles
    db.commit()
    return user_info(user)


@router.post('/admin/users/{user_id}/namespace/retry')
def retry_namespace(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail='用户不存在')
    provision_user_namespace(db, user)
    return user_info(user)
