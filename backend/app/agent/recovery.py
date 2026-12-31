"""MySQL lease primitives for checkpoint recovery.

A lease alone is not permission to run a graph or repeat a Kubernetes call.
The caller must also hold the per-thread PostgreSQL advisory lock and check
the operation's committed intent before executing any side effect.
"""
from app.services.system_logs import observe as observe_event
import logging
from datetime import timedelta
from sqlalchemy import select, update
from uuid import uuid4

from app.agent.runs import utcnow
from app.agent import accounting
from app.models.agent import AgentRun
from app.db.session import SessionLocal
from app.core.config import settings

logger = logging.getLogger(__name__)


def claim_resume(db, run_id, owner, lease_seconds):
    now = utcnow()
    run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
    if run is None or not (run.status == 'resume_pending' or
            (run.status == 'waiting_external' and run.graph_version == 'multi-op-v1')):
        return None
    if run.lease_until and run.lease_until > now:
        return None
    run.status = 'resume_pending'
    run.execution_epoch = (run.execution_epoch or 0) + 1
    run.lease_owner = owner
    run.lease_until = now + timedelta(seconds=lease_seconds)
    db.flush()
    return run.execution_epoch


def renew_lease(db, run_id, owner, epoch, lease_seconds):
    now = utcnow()
    result = db.execute(update(AgentRun).where(AgentRun.id == run_id, AgentRun.lease_owner == owner,
        AgentRun.execution_epoch == epoch, AgentRun.lease_until > now,
        AgentRun.status.in_(['resume_pending', 'running']))
        .values(lease_until=now + timedelta(seconds=lease_seconds)))
    return result.rowcount == 1


def _claim(run_id):
    owner = str(uuid4())
    with SessionLocal() as db:
        epoch = claim_resume(db, run_id, owner, settings.agent_recovery_lease_seconds)
        db.commit()
        return (owner, epoch) if epoch is not None else None


def _release(run_id, owner, epoch):
    with SessionLocal() as db:
        db.execute(update(AgentRun).where(AgentRun.id == run_id, AgentRun.lease_owner == owner,
            AgentRun.execution_epoch == epoch).values(lease_owner=None, lease_until=None))
        db.commit()


async def resume_with_lock(run_id, resume_graph):
    """Serialize one recovery segment across API and workers.

    The callback must fence its writes with owner and epoch, and must not
    repeat a committed business intent. It owns timeout and lease renewal.
    """
    import asyncio
    from app.agent.checkpoints import thread_lock
    async with thread_lock(run_id) as locked:
        if not locked:
            return False
        claim = await asyncio.to_thread(_claim, run_id)
        if not claim:
            return False
        owner, epoch = claim
        async def heartbeat():
            while True:
                await asyncio.sleep(max(1, min(20, settings.agent_recovery_lease_seconds // 3)))
                def renew():
                    with SessionLocal() as db:
                        ok = renew_lease(db, run_id, owner, epoch, settings.agent_recovery_lease_seconds)
                        db.commit()
                        return ok
                if not await asyncio.to_thread(renew):
                    return
        renewal = asyncio.create_task(heartbeat())
        try:
            await resume_graph(run_id, owner, epoch)
            return True
        finally:
            renewal.cancel()
            try:
                await renewal
            except asyncio.CancelledError:
                pass
            await asyncio.to_thread(_release, run_id, owner, epoch)


def _run_identity(run_id):
    from app.models.agent import OperationAudit
    with SessionLocal() as db:
        run = db.get(AgentRun, run_id)
        op = db.scalars(select(OperationAudit).where(OperationAudit.run_id == run_id)).first()
        if not run or not op or not run.conversation_id or run.graph_version not in ('phase2-v1', 'phase4-v1'):
            return None
        return run.user_id, run.conversation_id, op.operation_id, op.approval_status, run.graph_version


def _finish_recovery(run_id, user_id, conversation_id, operation_id, owner, epoch, result, text):
    from app.agent.runs import finish_run
    from app.models.agent import OperationAudit, AgentToolExecution, AgentConversation
    with SessionLocal() as db:
        conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
            AgentConversation.user_id == user_id).with_for_update()).first()
        if not conversation or conversation.active_run_id != run_id:
            return
        run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
        if not run or run.lease_owner != owner or run.execution_epoch != epoch or not run.lease_until or run.lease_until <= utcnow():
            return
        op = db.scalars(select(OperationAudit).where(OperationAudit.operation_id == operation_id).with_for_update()).first()
        if not op:
            return
        committed = op.intent_committed_at is not None
        from app.schemas.platform_action import ACTIONS
        platform = op.action_type in ACTIONS
        accepted = committed and op.execution_status in ('accepted', 'succeeded')
        rejected = op.approval_status in ('rejected', 'expired', 'cancelled')
        uncertain = op.execution_status == 'unknown'
        observing = platform and committed and not op.finished_at
        if platform and committed:
            text = (op.result_summary or '结果待核验，勿重复提交。') + ' 操作编号 ' + operation_id
        elif uncertain:
            text = '操作已提交，但结果暂时无法确认，请查看操作记录。'
        elif op.error_code == 'MODEL_CONFIG_UNAVAILABLE':
            text = '原任务绑定的个人模型已失效，未提交新操作。请重新配置后发起。'
        elif op.execution_status in ('failed', 'blocked'):
            text = '操作未能完成，请查看操作记录。'
        if not committed:
            op.execution_status = 'cancelled' if rejected else 'blocked'
            op.finished_at = utcnow()
        tool = db.scalars(select(AgentToolExecution).where(AgentToolExecution.operation_id == operation_id)).first()
        if tool and op.action_type == 'image_build' and committed:
            tool.execution_status = op.execution_status
            tool.finished_at = op.finished_at
        elif tool and not (platform and committed):
            tool.execution_status = op.approval_status if rejected else ('unknown' if uncertain else ('succeeded' if accepted else 'failed'))
            tool.finished_at = utcnow()
        # Commit the run and audit together so a concurrent observation cannot
        # finish the operation between reading its status and closing the run.
        finish_run(db, user_id, conversation_id, run_id,
            'partial' if observing or (platform and uncertain) else 'cancelled' if rejected else ('succeeded' if accepted and not uncertain else 'failed'), text,
            None if observing else 'EXTERNAL_RESULT_UNKNOWN' if uncertain else (None if accepted or rejected else 'OPERATION_BLOCKED'), lease_owner=owner, execution_epoch=epoch)


def validate_recovery_snapshot(snapshot, operation_id):
    if not snapshot.values or snapshot.values.get('operation_id') != operation_id:
        raise RuntimeError('checkpoint operation mismatch')
    interrupts = [item.value for task in snapshot.tasks for item in task.interrupts]
    if interrupts and (len(interrupts) != 1 or not isinstance(interrupts[0], dict) or
                       interrupts[0].get('operation_id') != operation_id):
        raise RuntimeError('checkpoint interrupt mismatch')
    return interrupts


@observe_event('recovery', None, success='completed')
async def resume_run(run_id, checkpointer):
    import asyncio
    from langgraph.types import Command
    from langchain_core.messages import AIMessage
    from app.agent.graph import build_graph
    from app.agent.operation_workflow import execute_agent_operation

    async def resume_graph_inner(run_id, owner, epoch):
        identity = await asyncio.to_thread(_run_identity, run_id)
        if not identity:
            return
        user_id, conversation_id, operation_id, decision, _ = identity
        from app.models.agent import OperationAudit
        from app.schemas.platform_action import ACTIONS
        with SessionLocal() as db:
            committed = db.scalar(select(OperationAudit.id).where(OperationAudit.operation_id==operation_id,
                OperationAudit.action_type.in_(tuple(ACTIONS)),OperationAudit.intent_committed_at.is_not(None)))
        if committed:
            await asyncio.to_thread(_finish_recovery,run_id,user_id,conversation_id,operation_id,owner,epoch,None,'')
            return
        async def execute(op_id):
            if op_id != operation_id or decision != 'approved':
                return {'ok': False, 'message': '操作未获批准或已取消'}
            # Cancellation cannot stop a running worker thread. Keep the advisory lock
            # until it returns, even when the caller times out or shuts down.
            worker = asyncio.create_task(asyncio.to_thread(execute_agent_operation, user_id, conversation_id, run_id, op_id, owner, epoch))
            try:
                return await asyncio.shield(worker)
            except asyncio.CancelledError:
                await worker
                raise
        graph = build_graph(None, None, max_iterations=1, max_tool_calls=1,
                            execute_approved=execute, prepare_operation=None, checkpointer=checkpointer)
        config = {'configurable': {'thread_id': run_id}}
        snapshot = await graph.aget_state(config)
        interrupts = validate_recovery_snapshot(snapshot, operation_id)
        if interrupts:
            payload = Command(resume=operation_id)
        elif snapshot.next and set(snapshot.next).issubset({'execute_approved', 'finalize'}):
            payload = None
        elif not snapshot.next and snapshot.values.get('operation_id') == operation_id:
            payload = None
        else:
            raise RuntimeError('checkpoint missing or incompatible')
        if snapshot.next:
            async for _ in graph.astream(payload, config, stream_mode='updates', durability='sync'):
                pass
            snapshot = await graph.aget_state(config)
        messages = snapshot.values.get('messages', [])
        text = messages[-1].content if messages and isinstance(messages[-1], AIMessage) else '操作状态请查看操作记录。'
        await asyncio.to_thread(_finish_recovery, run_id, user_id, conversation_id, operation_id, owner, epoch,
                                snapshot.values.get('operation_result'), text)
    async def resume_graph(run_id, owner, epoch):
        from app.agent.plan_scheduler import plan_identity, schedule
        plan_id = await asyncio.to_thread(plan_identity, run_id)
        if plan_id:
            with SessionLocal() as db:
                plan_owner = db.scalar(select(AgentRun.user_id).where(AgentRun.id == run_id))
            with accounting.run_scope(run_id, plan_owner):
                async with accounting.Step('plan_resume'):
                    return await schedule(run_id, plan_id, owner, epoch, checkpointer)
        from app.agent.observability import create_trace, _safe
        identity = await asyncio.to_thread(_run_identity, run_id)
        if not identity:
            return
        user_id, conversation_id, operation_id, _, version = identity
        trace = await asyncio.to_thread(_safe, create_trace, run_id, conversation_id, user_id, version)
        if trace:
            update_trace = getattr(trace, 'update', None)
            if update_trace:
                _safe(update_trace, metadata={'run_id': run_id, 'operation_id': operation_id})
            def record_trace():
                with SessionLocal() as db:
                    run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
                    if run and run.lease_owner == owner and run.execution_epoch == epoch:
                        ids = list(run.trace_ids or [])
                        if trace.trace_id not in ids:
                            ids.append(trace.trace_id)
                        run.trace_ids = ids
                        db.commit()
            try:
                await asyncio.to_thread(record_trace)
            except Exception as error:
                logger.warning('Recovery trace persistence failed: %s', type(error).__name__)
        try:
            with accounting.run_scope(run_id, user_id):
                async with accounting.Step('approval_resume', observation=trace):
                    return await resume_graph_inner(run_id, owner, epoch)
        finally:
            if trace:
                _safe(trace.end)
    return await resume_with_lock(run_id, resume_graph)


_tasks = set()

def start_resume(run_id, checkpointer):
    import asyncio
    task = asyncio.create_task(resume_run(run_id, checkpointer))
    _tasks.add(task)
    def completed(done):
        _tasks.discard(done)
        if done.cancelled():
            return
        error = done.exception()
        if error is not None:
            logger.warning('Agent resume task failed for run %s: %s', run_id, type(error).__name__)
    task.add_done_callback(completed)
    return task


def stop_approval_wait(run):
    if run.approval_wait_started_at:
        elapsed = max(0, int((utcnow() - run.approval_wait_started_at).total_seconds() * 1000))
        run.approval_wait_ms = (run.approval_wait_ms or 0) + elapsed
        run.approval_wait_started_at = None


def expire_approvals():
    from app.models.agent import AgentConversation, OperationAudit, AgentToolExecution
    with SessionLocal() as db:
        ids = list(db.execute(select(AgentRun.id, AgentRun.conversation_id, AgentRun.user_id, AgentRun.graph_version).distinct().join(
            OperationAudit, OperationAudit.run_id == AgentRun.id).where(
            AgentRun.status == 'awaiting_approval', OperationAudit.approval_status == 'pending',
            OperationAudit.expires_at <= utcnow()).limit(settings.agent_recovery_batch_size)).all())
    for run_id, conversation_id, user_id, version in ids:
        if version == 'multi-op-v1':
            from app.agent.plan_scheduler import expire_plan
            expire_plan(run_id)
            continue
        with SessionLocal() as db:
            conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id).with_for_update()).first()
            run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
            op = db.scalars(select(OperationAudit).where(OperationAudit.run_id == run_id).with_for_update()).first()
            if (conversation and run and op and conversation.active_run_id == run_id and
                    run.status == 'awaiting_approval' and op.approval_status == 'pending' and
                    not op.intent_committed_at and op.expires_at and op.expires_at <= utcnow()):
                op.approval_status = 'expired'
                op.execution_status = 'cancelled'
                op.finished_at = utcnow()
                db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == op.operation_id)
                           .values(execution_status='expired', finished_at=utcnow()))
                stop_approval_wait(run)
                run.status = 'cancelled'
                run.finished_at = utcnow()
                conversation.active_run_id = None
            db.commit()


def terminate_stale_preparations():
    """Safely close abandoned preparations; no business intent exists yet."""
    from app.models.agent import AgentConversation, OperationAudit, AgentToolExecution
    cutoff = utcnow() - timedelta(seconds=settings.agent_run_timeout_seconds + 60)
    with SessionLocal() as db:
        rows = list(db.execute(select(AgentRun.id, AgentRun.conversation_id, AgentRun.user_id, AgentRun.graph_version).where(
            AgentRun.status == 'preparing_approval', AgentRun.heartbeat_at < cutoff)
            .limit(settings.agent_recovery_batch_size)).all())
    for run_id, conversation_id, user_id, version in rows:
        if version == 'multi-op-v1':
            # Recover the durable proposal even if the process died just before the interrupt.
            with SessionLocal() as db:
                db.execute(update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == 'preparing_approval',
                    AgentRun.cancel_requested_at.is_(None)).values(status='resume_pending'))
                db.commit()
            continue
        with SessionLocal() as db:
            conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id).with_for_update()).first()
            run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
            op = db.scalars(select(OperationAudit).where(OperationAudit.run_id == run_id).with_for_update()).first()
            if (conversation and run and op and conversation.active_run_id == run_id and
                run.status == 'preparing_approval' and run.heartbeat_at and run.heartbeat_at < cutoff and
                op.approval_status == 'pending' and not op.intent_committed_at):
                op.approval_status = 'cancelled'
                op.execution_status = 'cancelled'
                op.finished_at = utcnow()
                run.status = 'interrupted'
                run.error_code = 'PREPARATION_INTERRUPTED'
                run.finished_at = utcnow()
                conversation.active_run_id = None
                db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == op.operation_id)
                           .values(execution_status='cancelled', finished_at=utcnow()))
            db.commit()


@observe_event('recovery', None, success='completed')
async def cleanup_checkpoints(saver):
    from app.agent.checkpoints import thread_lock
    cutoff = utcnow() - timedelta(days=settings.agent_checkpoint_retention_days)
    with SessionLocal() as db:
        ids = list(db.scalars(select(AgentRun.id).where(
            AgentRun.status.in_(['succeeded', 'partial', 'failed', 'cancelled', 'interrupted']),
            AgentRun.finished_at < cutoff, AgentRun.checkpoint_deleted_at.is_(None))
            .order_by(AgentRun.finished_at, AgentRun.id).limit(settings.agent_recovery_batch_size)).all())
    for run_id in ids:
        try:
            async with thread_lock(run_id) as locked:
                if not locked:
                    continue
                with SessionLocal() as db:
                    run = db.get(AgentRun, run_id)
                    eligible = (run and run.status in ('succeeded', 'partial', 'failed', 'cancelled', 'interrupted') and
                        run.finished_at and run.finished_at < cutoff and not run.checkpoint_deleted_at and
                        (not run.lease_until or run.lease_until <= utcnow()))
                if eligible:
                    await saver.adelete_thread(run_id)
                    with SessionLocal() as db:
                        run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
                        if run and run.status in ('succeeded', 'partial', 'failed', 'cancelled', 'interrupted'):
                            run.checkpoint_deleted_at = utcnow()
                        db.commit()
        except Exception as error:
            from app.services.system_logs import emit_event
            emit_event('agent','checkpoint_cleanup','failed',dependency='postgresql',run_id=run_id,error=error)
            logger.warning('Checkpoint cleanup failed for run %s: %s', run_id, type(error).__name__)


def finish_committed_platform_runs():
    # Only finalize already committed intents. Never enter the graph or issue a mutation.
    from app.models.agent import OperationAudit
    from app.schemas.platform_action import ACTIONS
    with SessionLocal() as db:
        rows = db.execute(select(AgentRun.id, AgentRun.user_id, AgentRun.conversation_id, OperationAudit.operation_id)
            .join(OperationAudit, OperationAudit.run_id == AgentRun.id)
            .where(AgentRun.status=='resume_pending', OperationAudit.action_type.in_(tuple(ACTIONS)),
                   OperationAudit.source=='agent', OperationAudit.actor_user_id==AgentRun.user_id,
                   OperationAudit.intent_committed_at.is_not(None),
                   (AgentRun.lease_until.is_(None) | (AgentRun.lease_until <= utcnow())))
            .limit(settings.agent_recovery_batch_size)).all()
    for run_id,user_id,conversation_id,op_id in rows:
        claim = _claim(run_id)
        if not claim:
            continue
        try:
            _finish_recovery(run_id,user_id,conversation_id,op_id,*claim,None,'')
        finally:
            _release(run_id,*claim)


@observe_event('recovery', None, success='completed')
async def recover_agent_runs():
    # 这个函数会在后台线程中执行过期审批和终止过时的准备工作，然后获取所有状态为 
    # "resume_pending" 的代理运行 ID，并使用 checkpoint_pool 来清理检查点和恢复运行。

    from app.agent.checkpoints import checkpoint_pool # 引入 checkpoint_pool 以便在恢复过程中使用
    from app.models.agent import OperationAudit
    import asyncio
    from app.services.platform_operations import reconcile_batch
    await asyncio.to_thread(accounting.cleanup)
    await asyncio.to_thread(reconcile_batch)
    await asyncio.to_thread(finish_committed_platform_runs)
    await asyncio.to_thread(expire_approvals) # 在后台线程中处理掉过期的审批
    await asyncio.to_thread(terminate_stale_preparations) # 在后台线程中清理长时间没有心跳的审批准备流程
    with SessionLocal() as db:
        ids = list(db.scalars(select(AgentRun.id).where(AgentRun.status == 'resume_pending')
                              .limit(settings.agent_recovery_batch_size)).all())
    from app.agent.plan_scheduler import pending_plans
    ids = dict.fromkeys([*ids, *await asyncio.to_thread(pending_plans)])
    async with checkpoint_pool() as saver:
        await cleanup_checkpoints(saver) # 清理过期的检查点，超过 agent_checkpoint_retention_days(默认3天) 的检查点将被删除
        for run_id in ids:
            try:
                await resume_run(run_id, saver)
            except Exception as error:
                from app.services.system_logs import emit_event
                emit_event('agent','recovery','failed',run_id=run_id,error=error)
                logger.warning('Agent recovery failed for run %s: %s', run_id, type(error).__name__)
                continue
