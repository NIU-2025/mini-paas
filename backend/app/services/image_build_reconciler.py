"""One durable queue slot across API replicas. All side effects have deterministic names."""
from app.services.system_logs import observe as observe_event
import logging
from datetime import timedelta

from sqlalchemy import select, update
from kubernetes.client.exceptions import ApiException

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import ContainerImage, ImageBuildTask as Task, OperationAudit, User
from app.models.agent import AgentToolExecution, AgentConversation, AgentMessage, AgentRun
from app.services.image_build_executor import Executor, RegistryCheckError, name
from app.services.image_build_registry import BuildError, inspect_image
from app.services.image_build_service import check_plan, now, require_builder

logger = logging.getLogger(__name__)


def finish(task, op, status, message):
    task.status = status
    task.finished_at = op.finished_at = now()
    task.active_fingerprint = None
    op.result_summary = message
    op.execution_status = 'succeeded' if status == 'succeeded' else 'failed'
    if status != 'succeeded':
        task.error_message = message
        task.error_code = op.error_code = status.upper()


def verified_digest(task):
    digest = inspect_image(task.target_image_ref, task.build_fingerprint, task.resolved_spec['ssh'])
    if not digest or (task.image_digest and digest != task.image_digest):
        raise BuildError('Registry 未返回预期的镜像摘要')
    return digest


@observe_event('build', None, success='completed')
def register(db, task, op):
    verified_digest(task)
    existing = db.scalar(select(ContainerImage).where(
        (ContainerImage.build_fingerprint == task.build_fingerprint) |
        (ContainerImage.image_ref == task.target_image_ref)).with_for_update())
    if existing:
        if existing.build_fingerprint != task.build_fingerprint or existing.image_digest != task.image_digest:
            raise BuildError('镜像目录发生冲突，未覆盖原记录')
        image = existing
    else:
        meta = task.build_spec['metadata']
        image = ContainerImage(display_name=meta['display_name'], description=meta['description'],
            image_ref=task.target_image_ref, image_digest=task.image_digest, build_fingerprint=task.build_fingerprint,
            build_task_id=task.id, is_active=task.auto_enable, ssh_supported=task.resolved_spec['ssh'])
        db.add(image)
        db.flush()
    task.container_image_id = image.id
    finish(task, op, 'succeeded', '镜像已登记' + ('并启用' if image.is_active else '，尚未启用'))


@observe_event('build', None, success='completed')
def scan_report(output):
    if 'SCAN_START\n' not in output or not output.rstrip().endswith('SCAN_END'):
        raise BuildError('扫描结果不完整，暂不登记镜像')
    rows = output.split('SCAN_START\n', 1)[1].rsplit('SCAN_END', 1)[0].splitlines()
    return {'critical': sum(line.startswith('CRITICAL ') for line in rows),
            'high': sum(line.startswith('HIGH ') for line in rows), 'findings': rows[:100]}


def advance(db, task, op, executor):
    if task.status == 'queued':
        actor = db.get(User, task.created_by)
        if not actor:
            raise BuildError('构建管理员已不存在')
        require_builder(db, actor)
        check_plan(task, op)
        if op.approval_status != 'approved' or not op.intent_committed_at:
            raise BuildError('构建任务缺少有效审批')
        if executor.read(task):
            task.status = 'building'
            task.job_name = name(task)
            return
        # A previous attempt might have pushed the image before losing its response.
        digest = inspect_image(task.target_image_ref, task.build_fingerprint, task.resolved_spec['ssh'])
        if task.image_digest and digest != task.image_digest:
            raise BuildError('审批后的镜像摘要发生变化')
        if digest:
            task.image_digest = digest
            task.status = 'scanning'
        else:
            # Import only a previously verified image by digest, never a mutable cache tag.
            cached = db.scalar(select(Task).where(Task.status == 'succeeded', Task.image_digest.is_not(None))
                               .order_by(Task.finished_at.desc()).limit(1))
            cache_ref = cached.target_image_ref.rsplit(':', 1)[0] + '@' + cached.image_digest if cached else None
            executor.ensure(task, cache_from=cache_ref)
            task.status = 'building'
            task.job_name = name(task)
        return
    scan = task.status == 'scanning'
    if scan and task.job_name != name(task, True):
        executor.ensure(task, True)
        task.job_name = name(task, True)
        return
    job = executor.read(task, scan)
    if not job:
        raise BuildError('构建或扫描 Job 已被删除')
    try:
        output = executor.logs(job, scan)
    except RegistryCheckError as exc:
        task.log_tail = str(exc)
        raise
    if not scan and output:
        task.log_tail = output
        if 'pushing layers' in output or 'pushing manifest' in output:
            task.status = 'pushing'
    if job.status.failed:
        if scan:
            task.log_tail = ((task.log_tail or '') + '\n' + output)[-12000:]
        raise BuildError('镜像安全扫描失败，未登记' if scan else '镜像构建或推送失败，请查看构建日志')
    if not job.status.succeeded:
        return
    if not scan:
        task.image_digest = verified_digest(task)
        task.status = 'scanning'
        return
    task.scan_result = scan_report(output)
    if task.scan_result['critical'] and task.resolved_spec['policy']['block_critical']:
        finish(task, op, 'scan_blocked', '发现严重漏洞，已阻止登记')
        return
    register(db, task, op)


def notify_conversation(db, task):
    """Append the outcome in the same transaction that releases this attempt's slot."""
    if task.source != 'agent':
        return
    conversation_id = db.scalar(select(AgentRun.conversation_id).join(OperationAudit,
        OperationAudit.run_id == AgentRun.id).where(OperationAudit.operation_id == task.operation_id,
        AgentRun.user_id == task.created_by))
    if not conversation_id:
        return
    conversation = db.scalar(select(AgentConversation).where(AgentConversation.id == conversation_id,
        AgentConversation.user_id == task.created_by, AgentConversation.status == 'active').with_for_update())
    if not conversation:
        return
    last = db.scalar(select(AgentMessage.sequence_no).where(AgentMessage.conversation_id == conversation_id)
                     .order_by(AgentMessage.sequence_no.desc()).limit(1).with_for_update())
    message = f'镜像构建任务 #{task.id}（第 {task.attempt_count} 次）'
    if task.status == 'succeeded':
        message += f'已登记镜像 #{task.container_image_id}，' + ('已启用' if task.auto_enable else '尚未启用')
        message += f'。\n\n镜像地址 `{task.target_image_ref}`\n\n摘要 `{task.image_digest}`'
        message += f"\n\n扫描结果：严重 {task.scan_result['critical']}，高危 {task.scan_result['high']}。"
    else:
        message += '未完成。' + (task.error_message or '请查看构建记录')
    db.add(AgentMessage(conversation_id=conversation_id, role='assistant', sequence_no=(last or 0) + 1,
                        content=message, message_status='complete', message_type='text'))
    conversation.last_message_at = now()


def close_pending(db):
    rows = db.execute(select(Task, OperationAudit).join(OperationAudit, Task.operation_id == OperationAudit.operation_id)
        .where(Task.status == 'awaiting_approval', (OperationAudit.expires_at <= now()) |
               OperationAudit.approval_status.in_(['rejected', 'cancelled', 'expired']) |
               OperationAudit.execution_status.in_(['blocked', 'cancelled', 'failed']))
        .limit(30).with_for_update(skip_locked=True))
    for task, op in rows:
        task.status = 'rejected' if op.approval_status == 'rejected' else 'cancelled'
        task.finished_at = task.cleaned_at = now()
        task.active_fingerprint = None
        if task.source == 'ui' and op.approval_status == 'pending':
            op.approval_status, op.execution_status, op.finished_at = 'expired', 'cancelled', now()


def reconcile():
    with SessionLocal.begin() as db:
        close_pending(db)
    with SessionLocal.begin() as db:
        active = db.scalar(select(Task).where(Task.run_slot == 'worker').with_for_update())
        if not active:
            task = db.scalar(select(Task).where(Task.status == 'queued').order_by(Task.id).limit(1).with_for_update())
            if task:
                task.run_slot, task.started_at = 'worker', now()
            return
        executor = Executor()
        if active.finished_at:
            if executor.cleanup(active):
                notify_conversation(db, active)
                active.run_slot = None
                active.cleaned_at = now()
            return
        op = db.scalar(select(OperationAudit).where(OperationAudit.operation_id == active.operation_id).with_for_update())
        try:
            if now() - active.started_at > timedelta(seconds=2 * settings.build_timeout_seconds + 180):
                raise BuildError('构建或扫描超时')
            advance(db, active, op, executor)
        except BuildError as exc:
            finish(active, op, 'failed', str(exc))
        except (ValueError, KeyError, TypeError):
            finish(active, op, 'failed', '构建参数、上下文或安全策略已变化，请重新生成方案')
        except ApiException as exc:
            if exc.status in (400, 401, 403, 422):
                finish(active, op, 'failed', f'Kubernetes 拒绝构建请求（HTTP {exc.status}），请检查权限、配额和配置')
            else:
                raise  # retry read-before-create on the next tick
        if op.source == 'agent' and op.finished_at:
            db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == op.operation_id)
                       .values(execution_status=op.execution_status, finished_at=op.finished_at,
                               error_code=op.error_code,result_summary='镜像构建已结束'))


async def worker():
    import asyncio
    while True:
        try:
            await asyncio.to_thread(reconcile)
        except Exception as exc:
            logger.warning('Build reconciliation pending: %s', type(exc).__name__)
        await asyncio.sleep(5)
