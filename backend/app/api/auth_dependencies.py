import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.core.security import decode_access_token
from app.db.dependencies import get_db
from app.models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl='/auth/login', auto_error=False)


def rejected(code):
    from app.services.system_logs import context

    if context.get().get('http_request_id'):
        context.get()['auth_failure'] = code


# 依赖项：获取经过身份验证的用户
def authenticated_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail='身份认证失败',
        headers={'WWW-Authenticate': 'Bearer'},
    )
    if not token:
        rejected('AUTH_TOKEN_MISSING')
        raise HTTPException(401, 'Not authenticated', headers={'WWW-Authenticate': 'Bearer'})
    try:
        payload = decode_access_token(token)  # 解码 JWT 令牌，获取用户 ID 和版本号
        user_id = int(payload['sub'])  # 获取用户 ID
        version = payload['ver']  # 获取版本号
        if user_id <= 0 or type(version) is not int or version < 0:
            raise ValueError('invalid claims')
    except jwt.ExpiredSignatureError:
        rejected('AUTH_TOKEN_EXPIRED')
        raise unauthorized from None
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError):
        rejected('AUTH_TOKEN_INVALID')
        raise unauthorized from None
    user = db.get(User, user_id)
    if (
        user is None
        or user.status != 'active'
        or user.email_verified_at is None
        or user.token_version != version
    ):
        rejected(
            'AUTH_USER_NOT_FOUND'
            if user is None
            else 'AUTH_USER_DISABLED'
            if user.status != 'active'
            else 'AUTH_USER_UNVERIFIED'
            if user.email_verified_at is None
            else 'AUTH_TOKEN_REVOKED'
        )
        raise unauthorized
    from app.services.system_logs import context

    if context.get().get('http_request_id'):
        context.get().update(
            actor_user_id=user.id,
            actor_name=user.username,
            actor_kind='admin' if any(r.role_code == 'admin' for r in user.roles) else 'user',
        )
    return user


# 依赖项：检查用户是否为管理员
def require_admin(user: User = Depends(authenticated_user)) -> User:
    if not any(role.role_code == 'admin' for role in user.roles):
        rejected('AUTH_PERMISSION_DENIED')
        raise HTTPException(status_code=403, detail='无权限')
    return user
