"""MySQL is authoritative for plan membership, approvals and final results."""
from uuid import uuid4
from sqlalchemy import select, update

from app.agent.runs import utcnow
from app.agent.tools.authorization import allowed_for_user
from app.agent.tools.platform import build_registry, OperationPlanInput
from app.db.session import SessionLocal
from app.models import User, Instance
from app.models.agent import (AgentConversation, AgentRun, AgentToolExecution, OperationAudit,
                              AgentOperationPlan as Plan, AgentOperationPlanItem as Item)
from app.services.operation_service import operation_info, OperationConflict

VERSION = 'multi-op-v1'
DONE = {'succeeded', 'failed', 'rejected', 'expired', 'blocked', 'unknown', 'cancelled'}
ACTIONS = {'create': '创建', 'start': '启动', 'stop': '停止', 'restart': '重启', 'delete': '删除'}
LABELS = {'succeeded': '成功', 'failed': '失败', 'rejected': '已拒绝', 'expired': '已过期',
          'blocked': '已阻断', 'unknown': '结果待确认，不自动重试', 'cancelled': '已取消',
          'waiting_external': '已提交，等待外部确认'}
OUTCOME = {'succeeded': '全部完成', 'partial': '部分完成', 'failed': '未成功完成',
           'cancelled': '已取消，已提交的操作不会回滚，仍由系统协调'}


def propose(user_id, conversation_id, run_id, arguments, observations, *, call_id=None):
    """Only accept targets in successful reads actually returned to this turn's model."""
    try:
        request = OperationPlanInput.model_validate(arguments)
    except ValueError:
        return {'ok': False, 'message': '请核对 1 至 5 项操作的参数、重复目标和依赖顺序，明确后再申请。'}
    edges = request.dependencies()
    ids = [str(uuid4()) for _ in request.operations]
    plan_id = str(uuid4())
    registry = build_registry(enable_writes=True)
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user or not allowed_for_user(user, registry.get('plan_instance_operations')):
            return {'ok': False, 'message': '没有权限执行该操作'}
        items = []
        for i, entry in enumerate(request.operations):
            args = entry.arguments
            if entry.action == 'create':
                if not (observations.get('get_instance_options') and observations.get('get_my_resource_quota')
                        and args.image_id in observations.get('images', set())):
                    return {'ok': False, 'message': '需要先查询可用镜像、规格和本人配额，请核实创建参数。'}
                name = args.name
            else:
                name = observations.get('instances', {}).get(args.instance_id)
                if not name or db.scalar(select(Instance.name).where(
                        Instance.id == args.instance_id, Instance.user_id == user_id)) != name:
                    return {'ok': False, 'message': '无法从本次查询唯一确定本人实例，请明确目标并重新查询。'}
            items.append(Item(id=ids[i], plan_id=plan_id, sequence_no=i, action_type=entry.action,
                arguments=args.model_dump(), resource_key=entry.key, resource_name=name,
                depends_on=[ids[j] for j in edges[i]], status='planned'))
        conversation = db.scalar(select(AgentConversation).where(AgentConversation.id == conversation_id,
            AgentConversation.user_id == user_id).with_for_update())
        run = db.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.conversation_id == conversation_id,
            AgentRun.user_id == user_id).with_for_update())
        if (not conversation or conversation.active_run_id != run_id or not run or run.status != 'running'
                or run.cancel_requested_at or db.scalar(select(OperationAudit.id).where(OperationAudit.run_id == run_id))
                or db.scalar(select(Plan.id).where(Plan.run_id == run_id))):
            raise OperationConflict('run changed')
        run.graph_version = VERSION
        run.status = 'preparing_approval'
        db.add(Plan(id=plan_id, user_id=user_id, run_id=run_id, total_items=len(items), status='planning'))
        db.flush()
        db.add_all(items)
        if call_id:
            from app.agent.tools.audit import attempt_key
            updated = db.execute(update(AgentToolExecution).where(
                AgentToolExecution.attempt_key==attempt_key(run_id,call_id),
                AgentToolExecution.tool_name=='plan_instance_operations',
                AgentToolExecution.execution_status=='started').values(
                execution_status='succeeded',finished_at=utcnow(),result_summary='计划已生成，等待逐项审批'))
            if updated.rowcount!=1:
                raise OperationConflict('plan attempt changed')
        db.commit()
    return {'ok': True, 'plan_id': plan_id}


def load_plan(db, run, *, lock=False):
    def rows(query):
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return db.scalars(query).all()
    plan, = rows(select(Plan).where(Plan.run_id == run.id, Plan.user_id == run.user_id))
    items = rows(select(Item).where(Item.plan_id == plan.id).order_by(Item.sequence_no))
    audits = {op.plan_item_id: op for op in rows(select(OperationAudit).where(
        OperationAudit.run_id == run.id, OperationAudit.actor_user_id == run.user_id))}
    if len(items) != plan.total_items or len(audits) != sum(bool(i.operation_id) for i in items) or any(
            item.operation_id != getattr(audits.get(item.id), 'operation_id', None) for item in items):
        raise OperationConflict('plan membership mismatch')
    return plan, items, audits


def plan_info(db, run):
    plan, items, audits = load_plan(db, run)
    return {'id': plan.id, 'run_id': run.id, 'status': plan.status, 'total_items': plan.total_items,
            'items': [dict(id=i.id, sequence_no=i.sequence_no, action_type=i.action_type,
                           resource_name=i.resource_name, depends_on=i.depends_on, status=i.status,
                           error_code=i.error_code, result_summary=i.result_summary,
                           operation=operation_info(audits[i.id]) if i.id in audits else None) for i in items]}


def transition(db, item, status, summary=None, code=None):
    item.status, item.result_summary, item.error_code = status, summary, code
    if status in DONE:
        item.finished_at = utcnow()
    if item.operation_id:
        db.execute(update(AgentToolExecution).where(AgentToolExecution.operation_id == item.operation_id)
                   .values(execution_status=status, finished_at=item.finished_at,
                           result_summary=summary or LABELS.get(status), error_code=code))


def block_dependents(db, items):
    by_id = {i.id: i for i in items}
    # Explicit edges may point forward. Propagate failures through the entire DAG.
    changed = True
    while changed:
        changed = False
        for item in items:
            if item.status == 'planned' and any(by_id[d].status in DONE - {'succeeded'} for d in item.depends_on):
                transition(db, item, 'blocked', '前置操作未成功', 'DEPENDENCY_FAILED')
                changed = True


def end_pending(db, item, op, status):
    op.approval_status = status
    op.execution_status = 'cancelled'
    op.finished_at = utcnow()
    op.result_summary = LABELS[status]
    transition(db, item, status)


def settle_decisions(db, run, plan, items):
    from app.agent.recovery import stop_approval_wait
    block_dependents(db, items)
    if not any(i.status == 'awaiting_approval' for i in items):
        stop_approval_wait(run)
        run.status = 'resume_pending'
        plan.status = 'executing'


def apply_decision(db, run, operation, decision):
    if run.graph_version != VERSION or run.cancel_requested_at:
        raise OperationConflict('plan unavailable')
    plan, items, audits = load_plan(db, run, lock=True)
    item = next((i for i in items if i.id == operation.plan_item_id), None)
    if (plan.status != 'awaiting_approval' or not item or item.status != 'awaiting_approval'
            or audits.get(item.id) is not operation or operation.intent_committed_at
            or operation.execution_status != 'pending' or operation.action_type != item.action_type):
        raise OperationConflict('item unavailable')
    if decision == 'rejected':
        end_pending(db, item, operation, decision)
    else:
        transition(db, item, decision)
    settle_decisions(db, run, plan, items)


def sync_external(db, items, audits):
    for item in items:
        op = audits.get(item.id)
        if not op or item.status in DONE:
            continue
        if op.approval_status in ('rejected', 'expired', 'cancelled'):
            transition(db, item, op.approval_status)
        elif (op.after_state or {}).get('was_unknown'):
            transition(db, item, 'unknown', '外部结果曾无法确认，后续操作已阻断', 'EXTERNAL_RESULT_UNKNOWN')
        elif op.execution_status in DONE:
            transition(db, item, op.execution_status, op.result_summary, op.error_code)
        elif op.intent_committed_at or op.execution_status in ('executing', 'accepted'):
            if item.status != 'waiting_external':
                transition(db, item, 'waiting_external')
    block_dependents(db, items)


def summarize(items, status):
    lines = [f'本次操作计划共 {len(items)} 项', '']
    for item in items:
        label = LABELS[item.status]
        reason = item.result_summary or item.error_code
        text = f'{item.sequence_no + 1}. {ACTIONS[item.action_type]} {item.resource_name}　{label}'
        if reason and reason != label and item.status != 'succeeded':
            text += f'（{reason}）'
        lines.append(text)
    return '\n'.join([*lines, '', f'本次计划{OUTCOME[status]}。'])


def cancel_plan(db, run):
    from app.agent.recovery import stop_approval_wait
    from app.agent.runs import finish_run
    plan, items, audits = load_plan(db, run, lock=True)
    sync_external(db, items, audits)
    for item in items:
        if item.status in DONE or item.status == 'waiting_external':
            continue
        if item.id in audits:
            end_pending(db, item, audits[item.id], 'cancelled')
        elif item.depends_on:
            transition(db, item, 'blocked', '计划已取消', 'PLAN_CANCELLED')
        else:
            transition(db, item, 'cancelled')
    stop_approval_wait(run)
    plan.status = 'cancelled'
    run.cancel_requested_at = plan.finished_at = utcnow()
    run.execution_epoch += 1
    run.lease_owner = run.lease_until = None
    return finish_run(db, run.user_id, run.conversation_id, run.id, 'cancelled',
                      summarize(items, 'cancelled'), plan_cancel=True)
