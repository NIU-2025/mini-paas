import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.core.security import decode_access_token
from app.db.dependencies import get_db
from app.models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl='/auth/login')

# 依赖项：获取经过身份验证的用户
def authenticated_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    unauthorized = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='身份认证失败',
                                 headers={'WWW-Authenticate': 'Bearer'})
    try:
        payload = decode_access_token(token) # 解码 JWT 令牌，获取用户 ID 和版本号
        user_id = int(payload['sub']) # 获取用户 ID
        version = payload['ver'] # 获取版本号
        if user_id <= 0 or type(version) is not int or version < 0:
            raise ValueError('invalid claims')
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError):
        raise unauthorized from None
    user = db.get(User, user_id)
    if user is None or user.status != 'active' or user.email_verified_at is None or user.token_version != version:
        raise unauthorized
    from app.services.system_logs import context
    if context.get().get("http_request_id"):
        context.get()["actor_user_id"] = user.id
    return user

# 依赖项：检查用户是否为管理员
def require_admin(user: User = Depends(authenticated_user)) -> User:
    if not any(role.role_code == 'admin' for role in user.roles):
        raise HTTPException(status_code=403, detail='无权限')
    return user
