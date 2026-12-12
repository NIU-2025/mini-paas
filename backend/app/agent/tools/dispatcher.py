from datetime import datetime, timezone
import json
from time import monotonic
from pydantic import ValidationError
from sqlalchemy import update
from app.models.agent import AgentToolExecution
from app.agent.tools.executor import execute
from app.agent.tools.authorization import allowed_for_user


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def bounded_result(result, byte_budget):
    data = json.dumps(result.get('data'), ensure_ascii=False, default=str).encode('utf-8')
    if len(data) <= max(0, byte_budget):
        return result
    return {**result, 'data': {'truncated': True, 'preview': data[:max(0, byte_budget)].decode('utf-8', errors='ignore')}}


def dispatch(registry, db, user, run_id, conversation_id, tool_call_id, name, arguments, cancelled=None):
    started = monotonic()
    tool = registry.get(name)
    # Values are omitted until a tool-specific redaction policy explicitly permits them.
    audit = AgentToolExecution(run_id=run_id, conversation_id=conversation_id, user_id=user.id,
        tool_call_id=tool_call_id, tool_name=tool.name if tool else 'unknown', arguments={},
        risk_level=tool.risk_level if tool else 'readonly',
        authorization_status='denied', execution_status='denied', started_at=_now())
    db.add(audit)
    executing = False

    def finish(code, message, data=None):
        status = ('succeeded' if code is None else 'timed_out' if code == 'TOOL_TIMEOUT' else
                  'denied' if code in ('FORBIDDEN', 'UNKNOWN_TOOL', 'INVALID_ARGUMENTS') else 'failed')
        duration = int((monotonic() - started) * 1000)
        if executing:
            summary = ('列表条目数: %s' % len(data) if isinstance(data, list) else '查询成功') if code is None else None
            values = {'execution_status': status, 'error_code': code, 'finished_at': _now(),
                      'duration_ms': duration, 'result_summary': summary}
            if code == 'FORBIDDEN':
                values['authorization_status'] = 'denied'
            updated = db.execute(update(AgentToolExecution).where(AgentToolExecution.id == audit.id,
                AgentToolExecution.execution_status == 'started').values(**values).execution_options(synchronize_session=False))
            if updated.rowcount == 0:
                code, message, data = 'TOOL_TIMEOUT', '工具查询超时', None
        else:
            audit.execution_status = status
            audit.error_code = code
            audit.finished_at = _now()
            audit.duration_ms = duration
        db.commit()
        return {'ok': code is None, 'tool_name': name, 'data': data,
                'error': None if code is None else {'code': code, 'message': message},
                'duration_ms': duration}

    if tool is None or not tool.enabled:
        return finish('UNKNOWN_TOOL', '工具不存在或不可用')
    roles = {role.role_code for role in user.roles}
    schema = tool.admin_input_schema if 'admin' in roles and tool.admin_input_schema else tool.input_schema
    try:
        parsed = schema.model_validate(arguments)
    except (ValidationError, TypeError, ValueError):
        return finish('INVALID_ARGUMENTS', '工具参数无效')
    audit.arguments = {key: value for key, value in parsed.model_dump().items()
                       if key in {'instance_id', 'user_id', 'tail_lines', 'limit'} and type(value) is int}
    if not allowed_for_user(user, tool):
        return finish('FORBIDDEN', '没有权限执行该查询')
    audit.authorization_status = 'allowed'
    if cancelled and cancelled():
        return finish('TOOL_TIMEOUT', '工具查询超时')
    audit.execution_status = 'started'
    db.commit()
    executing = True
    if cancelled and cancelled():
        return finish('TOOL_TIMEOUT', '工具查询超时')
    try:
        data = execute(tool, db, user, parsed)
    except PermissionError:
        return finish('FORBIDDEN', '没有权限访问该资源')
    except Exception:
        return finish('TOOL_ERROR', '查询暂时不可用')
    return finish(None, None, data)
