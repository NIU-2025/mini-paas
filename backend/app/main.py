import logging
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.db.dependencies import get_db
from app.db.session import SessionLocal
from app.core.config import settings
from app.api.users import router as users_router
from app.api.auth import router as auth_router
from app.api.monitoring import router as monitoring_router
from app.api.images import router as images_router
from app.api.instances import router as instances_router
from app.api.resource_quotas import router as resource_quotas_router
from app.api.terminal import router as terminal_router

logger = logging.getLogger('uvicorn.error')


def log_database_error(error: Exception) -> None:
    # 不记录异常原文：驱动异常可能包含连接参数或敏感信息。
    original = getattr(error, 'orig', error)
    code = original.args[0] if original.args and isinstance(original.args[0], int) else 'unknown'
    logger.warning('MySQL 检查失败：异常类型=%s，错误码=%s', type(original).__name__, code)
    if isinstance(original, RuntimeError) and 'cryptography' in str(original):
        logger.warning('MySQL 认证需要 cryptography；请在后端虚拟环境中安装 requirements.txt')


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info('正在检查 MySQL 连接：%s:%s/%s，用户=%s',
                settings.db_host, settings.db_port, settings.db_name, settings.db_user)
    try:
        with SessionLocal() as db:
            db.execute(text('SELECT 1'))
        logger.info('MySQL 连接成功，SELECT 1 已通过')
    except (SQLAlchemyError, RuntimeError) as error:
        log_database_error(error)
        logger.warning('应用继续启动；数据库恢复后就绪检查会自动重试')
    yield


app = FastAPI(title='Mini-PaaS', lifespan=lifespan)
app.include_router(users_router)
app.include_router(auth_router)
app.include_router(monitoring_router)
app.include_router(images_router)
app.include_router(instances_router)
app.include_router(resource_quotas_router)
app.include_router(terminal_router)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request, exc: RequestValidationError):
    # Never echo submitted passwords or verification codes in validation errors.
    return JSONResponse(status_code=422, content={'detail': [
        {'loc': list(error['loc']), 'msg': error['msg'], 'type': error['type']}
        for error in exc.errors()
    ]})


@app.get('/health/live')
def live():
    return {'status': 'alive'}


@app.get('/health/ready')
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text('SELECT 1'))
    except (SQLAlchemyError, RuntimeError) as error:
        log_database_error(error)
        raise HTTPException(status_code=503, detail='Database unavailable') from error
    return {'status': 'ready', 'database': 'connected'}
