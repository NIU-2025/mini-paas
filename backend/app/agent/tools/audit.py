from hashlib import sha256
import re
from uuid import uuid4
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from app.agent.runs import utcnow
from app.db.session import SessionLocal
from app.models.agent import AgentToolExecution as Execution
from app.schemas.platform_action import WRITES


def call_id(value):
    if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.:-]{1,64}', value):
        return value
    return 'call_' + uuid4().hex


def attempt_key(run_id, identifier):
    return sha256(f'{run_id}:{identifier}'.encode()).hexdigest()


def begin(db, run_id, conversation_id, user_id, identifier, tool, **attributes):
    row = Execution(attempt_key=attempt_key(run_id, identifier), run_id=run_id, conversation_id=conversation_id,
        user_id=user_id, tool_call_id=identifier, tool_name=tool.name if tool else 'unknown',
        risk_level=tool.risk_level if tool else 'readonly', started_at=utcnow(), **attributes)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if db.scalar(select(Execution.id).where(Execution.attempt_key==attempt_key(run_id,identifier))):
            return None
        raise
    return row


def record_rejection(user_id, conversation_id, run_id, call, code):
    from app.agent.tools.platform import build_registry
    with SessionLocal() as db:
        tool = build_registry(catalog=True, enable_writes=True).get(call['name'])
        begin(db, run_id, conversation_id, user_id, call_id(call.get('id')), tool, arguments={},
              authorization_status='denied', execution_status='denied', error_code=code, finished_at=utcnow())
        db.commit()


def start_write(db, user, tool, run_id, conversation_id, identifier, arguments):
    from app.agent.tools.authorization import allowed_for_user
    allowed = bool(user and tool and tool.enabled and allowed_for_user(user, tool))
    valid, summary = False, {}
    if allowed:
        try:
            parsed = tool.input_schema.model_validate(arguments)
            valid = True
            if tool.name in WRITES:
                summary = parsed.model_dump(exclude_none=True)
            elif tool.name == 'plan_instance_operations':
                summary = {'actions':[item.action for item in parsed.operations]}
            elif tool.internal and hasattr(parsed,'instance_id'):
                summary = {'instance_id':parsed.instance_id}
        except (ValueError, TypeError):
            pass
    code = None if valid else 'INVALID_ARGUMENTS' if allowed else 'FORBIDDEN'
    row = begin(db,run_id,conversation_id,user.id,identifier,tool,arguments=summary,
                execution_status='denied' if code else 'started',authorization_status='allowed' if allowed else 'denied',
                error_code=code,finished_at=utcnow() if code else None)
    db.commit()
    if row is None and valid and tool.internal:
        # A reclaimed, fenced plan item may resume the same unfinished preflight.
        return bool(db.scalar(select(Execution.id).where(
            Execution.attempt_key==attempt_key(run_id,identifier), Execution.tool_name==tool.name,
            Execution.user_id==user.id, Execution.operation_id.is_(None), Execution.execution_status=='started')))
    return row is not None and valid


def finish_write(run_id, identifier, result, fence=None):
    with SessionLocal() as db:
        if fence:
            from app.models.agent import AgentRun
            if not db.scalar(select(AgentRun.id).where(AgentRun.id==run_id, AgentRun.lease_owner==fence[0],
                    AgentRun.execution_epoch==fence[1],AgentRun.lease_until>utcnow()).with_for_update()):
                return
        values = dict(execution_status='succeeded' if result.get('ok') else 'failed', finished_at=utcnow(),
                      error_code=None if result.get('ok') else result.get('code','PREFLIGHT_FAILED'),
                      result_summary=('计划已生成' if result.get('plan_id') else '无需提交') if result.get('ok') else '未通过预检查')
        db.execute(update(Execution).where(Execution.attempt_key==attempt_key(run_id,identifier),
            Execution.execution_status=='started',Execution.operation_id.is_(None)).values(**values))
        db.commit()
