import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.core.security import decode_access_token
from app.db.dependencies import get_db
from app.models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl='/auth/login')


def authenticated_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    unauthorized = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='身份认证失败',
                                 headers={'WWW-Authenticate': 'Bearer'})
    try:
        payload = decode_access_token(token)
        user_id = int(payload['sub'])
        version = payload['ver']
        if user_id <= 0 or type(version) is not int or version < 0:
            raise ValueError('invalid claims')
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError):
        raise unauthorized from None
    user = db.get(User, user_id)
    if user is None or user.status != 'active' or user.email_verified_at is None or user.token_version != version:
        raise unauthorized
    return user


def require_admin(user: User = Depends(authenticated_user)) -> User:
    if not any(role.role_code == 'admin' for role in user.roles):
        raise HTTPException(status_code=403, detail='无权限')
    return user
