from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from app.api.users import user_info
from app.core.config import settings
from app.core.security import create_access_token, hash_password, verify_password
from app.db.dependencies import get_db
from app.models import Role, User, UserResourceQuota
from app.schemas.auth import EmailRequest, LoginRequest, RegisterRequest, ResetRequest
from app.services.namespace_service import provision_user_namespace
from app.services.verification_service import latest_code_for_update, send_code, utcnow, verify_record

router = APIRouter(prefix='/auth')

# 固定的虚拟哈希仅用于不存在账号时保持密码验证耗时接近正常流程。
_DUMMY_HASH = hash_password('not-a-real-user-password')


@router.post('/login')
def login(body: LoginRequest, db: Session = Depends(get_db)):
    account = body.account.strip().lower()
    user = db.scalars(select(User).where(or_(User.username == account, User.email == account))).first()
    valid = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not valid or user.status != 'active' or user.email_verified_at is None:
        from app.api.auth_dependencies import rejected
        rejected('AUTH_LOGIN_FAILED' if not user or not valid else 'AUTH_USER_DISABLED' if user.status!='active' else 'AUTH_USER_UNVERIFIED')
        raise HTTPException(status_code=401, detail='账号或密码错误', headers={'WWW-Authenticate': 'Bearer'})
    from app.services.system_logs import emit_event
    emit_event('auth','login','succeeded',actor_user_id=user.id,actor_name=user.username)
    return {'access_token': create_access_token(user.id, user.token_version), 'token_type': 'bearer',
            'expires_in': settings.access_token_expire_minutes * 60, 'user': user_info(user)}


@router.post('/registration-codes')
def registration_codes(body: EmailRequest, request: Request, db: Session = Depends(get_db)):
    send_code(db, str(body.email), 'register', request.client.host if request.client else None)
    return {'message': '如果邮箱可以注册，验证码将发送到邮箱'}


@router.post('/password-reset-codes')
def password_reset_codes(body: EmailRequest, request: Request, db: Session = Depends(get_db)):
    send_code(db, str(body.email), 'reset_password', request.client.host if request.client else None)
    return {'message': '如果邮箱符合条件，验证码将发送到邮箱'}


def consume_code(db: Session, email: str, purpose: str, code: str):
    record = latest_code_for_update(db, email, purpose)
    if record is None or not verify_record(record, email, purpose, code, utcnow()):
        # Persist failed attempts before returning; rollback would defeat the limit.
        db.commit()
        raise HTTPException(status_code=400, detail='验证码无效或已过期')


@router.post('/register')
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    email = str(body.email)
    consume_code(db, email, 'register', body.code)
    role = db.scalar(select(Role).where(Role.role_code == 'user'))
    if role is None:
        db.rollback()
        raise HTTPException(status_code=503, detail='用户注册暂不可用')
    user = User(username=body.username, email=email, password_hash=hash_password(body.password),
                status='active', email_verified_at=utcnow(), namespace_name=body.username,
                namespace_status='pending', token_version=0, roles=[role])
    db.add(user)
    try:
        db.flush()
        db.add(UserResourceQuota(user_id=user.id,
            cpu_quota_millicores=settings.default_user_quota_cpu_millicores,
            memory_quota_mib=settings.default_user_quota_memory_mib,
            storage_quota_gib=settings.default_user_quota_storage_gib,
            cpu_allocated_millicores=0, memory_allocated_mib=0, storage_allocated_gib=0,
            k8s_sync_status='pending', quota_version=1, k8s_synced_version=0))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail='用户名或邮箱不可用') from None
    # The DB transaction ends before the external API call; failure preserves the account.
    provision_user_namespace(db, user)
    return user_info(user)


@router.post('/password-reset')
def reset_password(body: ResetRequest, db: Session = Depends(get_db)):
    email = str(body.email)
    consume_code(db, email, 'reset_password', body.code)
    user = db.scalars(select(User).where(User.email == email).with_for_update()).first()
    if user is None:
        db.rollback()
        raise HTTPException(status_code=400, detail='验证码无效或已过期')
    user.password_hash = hash_password(body.new_password)
    user.token_version += 1
    db.commit()
    return {'message': '密码已重置'}
