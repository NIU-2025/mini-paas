"""One fenced segment per plan. Never wait for Kubernetes reconciliation under a lease."""
from app.services.system_logs import observe as observe_event
import asyncio
from sqlalchemy import select
from app.agent.operation_plans import (VERSION, DONE, Item, Plan, load_plan, plan_info, sync_external,
    transition, summarize, end_pending, settle_decisions, block_dependents)
from app.agent.operation_workflow import prepare_agent_operation, execute_agent_operation
from app.agent.runs import finish_run, utcnow
from app.core.config import settings
from app.db.session import SessionLocal
from app.models.agent import AgentConversation, AgentRun, OperationAudit
from app.services.operation_service import OperationConflict


def _lock_run(db, run_id):
    cid = db.scalar(select(AgentRun.conversation_id).where(AgentRun.id == run_id))
    conversation = db.scalar(select(AgentConversation).where(AgentConversation.id == cid).with_for_update())
    run = db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
    if (not run or run.graph_version != VERSION or not conversation or conversation.active_run_id != run.id
            or conversation.user_id != run.user_id or run.cancel_requested_at):
        raise OperationConflict('inactive plan')
    return run


def activate(run_id, plan_id, usage=None):
    with SessionLocal() as db:
        run = _lock_run(db, run_id)
        plan, _, _ = load_plan(db, run, lock=True)
        if plan.id != plan_id or run.status != 'preparing_approval' or plan.status != 'planning':
            raise OperationConflict('unexpected plan checkpoint')
        run.status = 'resume_pending'
        db.commit()


def current_plan(run_id):
    with SessionLocal() as db:
        return plan_info(db, db.get(AgentRun, run_id))


def expire_plan(run_id):
    with SessionLocal() as db:
        try:
            run = _lock_run(db, run_id)
        except OperationConflict:
            return
        if run.status != 'awaiting_approval':
            return
        plan, items, audits = load_plan(db, run, lock=True)
        for item in items:
            op = audits.get(item.id)
            if (item.status == 'awaiting_approval' and op and op.approval_status == 'pending'
                    and not op.intent_committed_at and op.expires_at <= utcnow()):
                end_pending(db, item, op, 'expired')
        settle_decisions(db, run, plan, items)
        db.commit()


def _fenced(db, run_id, fence):
    run = _lock_run(db, run_id)
    if (run.status != 'resume_pending' or (run.lease_owner, run.execution_epoch) != fence
            or not run.lease_until or run.lease_until <= utcnow()):
        raise OperationConflict('plan lease lost')
    return run


def _advance(run_id, fence):
    """Commit one transition before dispatch. Interrupted preparations have no audit yet."""
    with SessionLocal() as db:
        run = _fenced(db, run_id, fence)
        plan, items, audits = load_plan(db, run, lock=True)
        sync_external(db, items, audits)
        now = utcnow()
        for item in items:
            op = audits.get(item.id)
            if (item.status in ('awaiting_approval', 'approved', 'executing') and op
                    and not op.intent_committed_at and op.expires_at <= now):
                end_pending(db, item, op, 'expired')
        block_dependents(db, items)
        complete = {i.id for i in items if i.status == 'succeeded'}
        pending = [i for i in items if i.status == 'awaiting_approval']
        approved = [i for i in items if i.status in ('approved', 'executing')]
        ready = [i for i in items if i.status == 'preparing' or
                 (i.status == 'planned' and complete.issuperset(i.depends_on))]
        work = []
        if all(i.status in DONE for i in items):
            status = 'succeeded' if len(complete) == len(items) else 'partial' if complete else 'failed'
            plan.status, plan.finished_at = status, now
            if not finish_run(db, run.user_id, run.conversation_id, run_id, status, summarize(items, status),
                              lease_owner=fence[0], execution_epoch=fence[1]):
                raise OperationConflict('cannot finalize plan')
            return 'finished', []
        if ready and not approved:
            plan.status = 'planning'
            step = 'prepare'
            for i in ready:
                i.status = 'preparing'
                work.append((run.user_id, run.conversation_id, run_id,
                             {'id': i.id, 'name': i.action_type + '_instance', 'args': i.arguments}))
        elif pending:
            run.status = plan.status = 'awaiting_approval'
            run.approval_wait_started_at = now
            step = 'pause'
        elif approved:
            plan.status = 'executing'
            step = 'execute'
            for i in approved:
                op = audits[i.id]
                if (op.approval_status != 'approved' or op.execution_status != 'pending'
                        or op.intent_committed_at or not complete.issuperset(i.depends_on)):
                    raise OperationConflict('not allowed to dispatch')
                transition(db, i, 'executing')
                work.append((run.user_id, run.conversation_id, run_id, i.operation_id, *fence))
        else:
            run.status = plan.status = 'waiting_external'
            step = 'pause'
        db.commit()
        return step, work


def _prepare(user_id, conversation_id, run_id, call, fence):
    try:
        result = prepare_agent_operation(user_id, conversation_id, run_id, call, fence=fence)
    except Exception:
        result = {'message': '预检查服务暂不可用'}
    if result.get('operation_id'):
        return
    with SessionLocal() as db:
        run = _fenced(db, run_id, fence)
        _, items, _ = load_plan(db, run, lock=True)
        item = next(i for i in items if i.id == call['id'])
        if item.status == 'preparing' and not item.operation_id:
            reason = result['message']
            if result.get('details'):
                reason += '，' + '，'.join(f"{r['resource']} 需要 {r['requested']}{r['unit']}，剩余 {r['available']}{r['unit']}"
                                           for r in result['details'])
            transition(db, item, 'failed', reason, result.get('code', 'PREFLIGHT_FAILED'))
            db.commit()


@observe_event('plan', None, success='completed')
async def dispatch_batch(step, work, fence):
    semaphore = asyncio.Semaphore(min(3, settings.agent_max_parallel_write_operations))

    async def dispatch(args):
        async with semaphore:
            if step == 'prepare':
                return await asyncio.to_thread(_prepare, *args, fence)
            return await asyncio.to_thread(execute_agent_operation, *args)

    # A cancelled to_thread future cannot stop the underlying Kubernetes request.
    batch = asyncio.gather(*(dispatch(args) for args in work), return_exceptions=True)
    try:
        results = await asyncio.shield(batch)
    except asyncio.CancelledError:
        await batch
        raise
    for result in results:
        if isinstance(result, BaseException):
            raise result


def plan_identity(run_id):
    with SessionLocal() as db:
        return db.scalar(select(Plan.id).join(AgentRun).where(Plan.run_id == run_id,
            Plan.user_id == AgentRun.user_id, AgentRun.graph_version == VERSION))


def matches_interrupt(snapshot, plan_id):
    interrupts = [i.value for task in snapshot.tasks for i in task.interrupts]
    return bool(plan_id and (snapshot.values or {}).get('plan_id') == plan_id and
                interrupts == [{'plan_id': plan_id}])


@observe_event('plan', None, success='completed')
async def schedule(run_id, plan_id, owner, epoch, saver):
    from app.agent.graph import build_graph
    from langgraph.types import Command
    graph = build_graph(None, None, max_iterations=1, max_tool_calls=1, checkpointer=saver)
    config = {'configurable': {'thread_id': run_id}}
    snapshot = await graph.aget_state(config)
    if snapshot.next in (('prepare_operation',), ('wait_approval',)) and not matches_interrupt(snapshot, plan_id):
        # Crash between proposal commit and the synchronous LangGraph interrupt.
        # Rebuild only the pause, never run the model or replay an operation.
        plan = await asyncio.to_thread(current_plan, run_id)
        if (plan['status'] == 'planning' and all(i['status'] == 'planned' for i in plan['items'])
                and (snapshot.values or {}).get('plan_id') in (None, plan_id)
                and not (snapshot.values or {}).get('operation_id')):
            await graph.aupdate_state(config, {'plan_id': plan_id}, as_node='prepare_operation')
            await graph.ainvoke(None, config, durability='sync')
            snapshot = await graph.aget_state(config)
    if not matches_interrupt(snapshot, plan_id):
        raise OperationConflict('plan checkpoint mismatch')
    fence = (owner, epoch)
    while True:
        step, work = await asyncio.to_thread(_advance, run_id, fence)
        if step == 'finished':
            # This branch only closes the graph. No tool can execute via Command.resume.
            await graph.ainvoke(Command(resume=plan_id), config, durability='sync')
            return
        if step == 'pause':
            return
        await dispatch_batch(step, work, fence)


def pending_plans():
    """Only wake idle plans on audit changes, not on every browser poll."""
    with SessionLocal() as db:
        changed = select(OperationAudit.id).join(Item, OperationAudit.plan_item_id == Item.id).where(
            OperationAudit.run_id == AgentRun.id, Item.status == 'waiting_external',
            OperationAudit.execution_status.in_(DONE)).exists()
        # Cancellation ends scheduling, but committed operations still receive final audit results.
        passive = db.scalars(select(AgentRun.id).where(AgentRun.graph_version == VERSION,
            AgentRun.status.in_(['cancelled', 'awaiting_approval']), changed)
            .limit(settings.agent_recovery_batch_size)).all()
        for run_id in passive:
            run = db.scalar(select(AgentRun).where(AgentRun.id == run_id).with_for_update())
            if run and run.status in ('cancelled', 'awaiting_approval'):
                _, items, audits = load_plan(db, run, lock=True)
                sync_external(db, items, audits)
            db.commit()
        return list(db.scalars(select(AgentRun.id).join(Plan, Plan.run_id == AgentRun.id).where(
            AgentRun.graph_version == VERSION, Plan.finished_at.is_(None),
            (AgentRun.lease_until.is_(None) | (AgentRun.lease_until <= utcnow())),
            ((AgentRun.status == 'resume_pending') | ((AgentRun.status == 'waiting_external') & changed)))
            .order_by(Plan.updated_at).limit(settings.agent_recovery_batch_size)))
