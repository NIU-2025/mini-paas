import logging
import asyncio
from contextlib import suppress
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
from app.api.workload_monitor import router as workload_monitor_router
from app.api.platform_management import router as platform_management_router
from app.api.images import router as images_router
from app.api.image_builds import router as builds_router
from app.api.instances import router as instances_router
from app.api.resource_quotas import router as resource_quotas_router
from app.api.terminal import router as terminal_router
from app.api.agent import router as agent_router
from app.api.admin_agent import router as admin_agent_router
from app.api.knowledge import router as knowledge_router
from app.api.knowledge_reports import router as reports_router
from app.api.personal_model_config import router as personal_model_router
from app.api.embedding import router as embedding_router

logger = logging.getLogger('uvicorn.error')


def log_database_error(error: Exception) -> None:
    # 不记录异常原文：驱动异常可能包含连接参数或敏感信息。
    original = getattr(error, 'orig', error)
    code = original.args[0] if original.args and isinstance(original.args[0], int) else 'unknown'
    logger.warning('MySQL 检查失败：异常类型=%s，错误码=%s', type(original).__name__, code)
    if isinstance(original, RuntimeError) and 'cryptography' in str(original):
        logger.warning('MySQL 认证需要 cryptography；请在后端虚拟环境中安装 requirements.txt')


def _recover_agent_runs():
    from app.agent.runs import recover_stale_runs
    from app.services.personal_model_config import expire_unused_versions
    with SessionLocal() as db:
        recover_stale_runs(db, settings.agent_run_timeout_seconds)
    with SessionLocal.begin() as db:
        expire_unused_versions(db)


async def _plan_recovery_loop(app):
    from app.agent.plan_scheduler import pending_plans
    from app.agent.recovery import expire_approvals, terminate_stale_preparations, resume_run
    while True:
        try:
            saver = app.state.checkpointer
            if saver is None:
                await asyncio.sleep(settings.checkpoint_retry_interval_seconds)
                continue
            await asyncio.to_thread(expire_approvals)
            await asyncio.to_thread(terminate_stale_preparations)
            for run_id in await asyncio.to_thread(pending_plans):
                try:
                    await resume_run(run_id, saver)
                except Exception as error:
                    logger.warning('Plan recovery failed for %s: %s', run_id, type(error).__name__)
        except Exception as error:
            logger.warning('Plan scan unavailable: %s', type(error).__name__)
        await asyncio.sleep(5)


async def _agent_recovery_loop():
    while True:
        try:
            await asyncio.to_thread(_recover_agent_runs)
        except Exception as error:
            logger.warning('Agent recovery unavailable: %s', type(error).__name__)
        await asyncio.sleep(60)


async def _checkpoint_manager(app):
    from app.agent.checkpoints import checkpoint_pool, check_checkpoint
    context = None
    saver = None
    plans = None
    last_status = None
    if not settings.checkpoint_db_password:
        app.state.checkpoint_status = 'disabled'
        logger.info('Checkpoint disabled: configuration missing')
        return
    try:
        while True:
            if saver is None:
                app.state.checkpoint_status = 'connecting'
                try:
                    candidate = checkpoint_pool()
                    saver = await candidate.__aenter__()
                    context = candidate
                except Exception as error:
                    app.state.checkpoint_status = 'unavailable'
                    if last_status != 'unavailable':
                        logs.emit_event('system','checkpoint_connect','failed',dependency='postgresql',error=error)
                        logger.warning('Checkpoint unavailable: %s', type(error).__name__)
                    last_status = 'unavailable'
                    await asyncio.sleep(settings.checkpoint_retry_interval_seconds)
                    continue
            try:
                async with asyncio.timeout(settings.checkpoint_db_connect_timeout_seconds):
                    await check_checkpoint(saver)
            except Exception as error:
                app.state.checkpointer = None
                app.state.checkpoint_status = 'unavailable'
                if last_status != 'unavailable':
                    logs.emit_event('system','checkpoint_probe','failed',dependency='postgresql',error=error)
                    logger.warning('Checkpoint check failed: %s', type(error).__name__)
                last_status = 'unavailable'
            else:
                app.state.checkpointer = saver
                app.state.checkpoint_status = 'available'
                if last_status != 'available':
                    logs.emit_event('system','checkpoint_ready','succeeded',dependency='postgresql')
                    logger.info('Checkpoint available: connection and migration version verified')
                last_status = 'available'
                if plans is None:
                    plans = asyncio.create_task(_plan_recovery_loop(app))
            await asyncio.sleep(settings.checkpoint_retry_interval_seconds)
    finally:
        app.state.checkpointer = None
        if plans:
            plans.cancel()
            with suppress(asyncio.CancelledError):
                await plans
        if context:
            await context.__aexit__(None, None, None)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logs.start()
    logs.emit_event('system','startup','started')
    app.state.checkpointer = None
    app.state.checkpoint_status = 'connecting' if settings.checkpoint_db_password else 'disabled'
    checkpoint_task = asyncio.create_task(_checkpoint_manager(app))
    logger.info('正在检查 MySQL 连接：%s:%s/%s，用户=%s',
                settings.db_host, settings.db_port, settings.db_name, settings.db_user)
    try:
        with SessionLocal() as db:
            db.execute(text('SELECT 1'))
        logs.emit_event('system','mysql_probe','succeeded',dependency='mysql')
        logger.info('MySQL 连接成功，SELECT 1 已通过')
    except (SQLAlchemyError, RuntimeError) as error:
        logs.emit_event('system','mysql_probe','failed',error=error,dependency='mysql')
        log_database_error(error)
        logger.warning('应用继续启动；数据库恢复后就绪检查会自动重试')
    from app.agent.observability import initialize_langfuse, _safe
    from app.core.model_transport import _context as model_tls_context
    warmup = asyncio.gather(asyncio.to_thread(_safe, initialize_langfuse),
                            asyncio.to_thread(_safe, model_tls_context))
    recovery = asyncio.create_task(_agent_recovery_loop())
    if settings.image_build_enabled:
        from app.services.image_build_reconciler import worker
        builds = asyncio.create_task(worker())
    try:
        yield
    finally:
        if settings.image_build_enabled:
            builds.cancel()
            with suppress(asyncio.CancelledError):
                await builds
        if not warmup.done():
            warmup.cancel()
            with suppress(asyncio.CancelledError):
                await warmup
        checkpoint_task.cancel()
        with suppress(asyncio.CancelledError):
            await checkpoint_task
        recovery.cancel()
        with suppress(asyncio.CancelledError):
            await recovery
        logs.emit_event("system","shutdown","succeeded")
        await asyncio.to_thread(logs.close)


app = FastAPI(title='Mini-PaaS', lifespan=lifespan)
from app.services import system_logs as logs
from app.api.system_logs import router as log_router
app.add_middleware(logs.RequestLog)
app.include_router(log_router)
app.include_router(users_router)
app.include_router(auth_router)
app.include_router(monitoring_router)
app.include_router(workload_monitor_router)
app.include_router(platform_management_router)
app.include_router(images_router)
app.include_router(builds_router)
app.include_router(instances_router)
app.include_router(resource_quotas_router)
app.include_router(terminal_router)
from app.evaluation import api as evaluation_api
app.include_router(evaluation_api.router)
app.include_router(evaluation_api.personal)
app.include_router(agent_router)
app.include_router(admin_agent_router)
app.include_router(knowledge_router)
app.include_router(reports_router)
app.include_router(personal_model_router)
app.include_router(embedding_router)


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
