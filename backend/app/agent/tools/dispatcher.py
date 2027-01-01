from datetime import datetime, timezone
import json
import re
from time import monotonic
from pydantic import ValidationError
from sqlalchemy import update
from app.models.agent import AgentToolExecution
from app.agent.tools.executor import execute
from app.agent.tools.authorization import allowed_for_user
from app.core.token_budget import BudgetError, count_object
from app.services.personal_model_config import ModelConfigError


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def tool_result_view(result):
    """Use the same string conversion as graph ToolMessage serialization."""
    try:
        return json.loads(json.dumps(result, ensure_ascii=False, default=str, allow_nan=False))
    except (TypeError, ValueError):
        raise BudgetError('UNSUPPORTED_INPUT', '工具结果无法安全计量，请缩小查询范围。') from None


def bounded_token_result(result, token_budget):
    """Trim list details only; retain all non-list fields and result status."""
    actual = count_object(result)
    def rejected(reason, message, minimum=None):
        return BudgetError('TOOL_BUDGET_EXCEEDED',message, trigger_location='bounded_token_result',
            scope='single_tool', actual_tokens=actual, limit_tokens=token_budget, reason=reason, minimum_tokens=minimum)

    if actual <= token_budget:
        return result
    data = result.get('data')
    if isinstance(data, list):
        fixed = {**result, 'data': {'items': [], 'truncated': True}}
        items, key = data, 'items'
    elif isinstance(data, dict):
        keys = [key for key, value in data.items() if isinstance(value, list)]
        if not keys:
            raise rejected('unsafe_trim','工具结果过大且无法安全裁剪，请缩小查询范围。')
        fixed = {**result, 'data': {**data, 'truncated': True}}
        for key in keys:
            fixed['data'][key] = []
        if count_object(fixed) > token_budget:
            raise rejected('required_fields','工具结果的关键字段超过预算，请缩小查询范围。',count_object(fixed))
        for key in keys:
            for item in data[key]:
                fixed['data'][key].append(item)
                if count_object(fixed) > token_budget:
                    fixed['data'][key].pop()
                    break
        return fixed
    else:
        raise rejected('unsafe_trim','工具结果过大且无法安全裁剪，请缩小查询范围。')
    if count_object(fixed) > token_budget:
        raise rejected('required_fields','工具结果的关键字段超过预算，请缩小查询范围。',count_object(fixed))
    for item in items:
        fixed['data'][key].append(item)
        if count_object(fixed) > token_budget:
            fixed['data'][key].pop()
            break
    return fixed


def dispatch(registry, db, user, run_id, conversation_id, tool_call_id, name, arguments, cancelled=None):
    started = monotonic()
    tool = registry.get(name)
    # Values are omitted until a tool-specific redaction policy explicitly permits them.
    from app.agent.tools.audit import begin, call_id
    audit = begin(db,run_id,conversation_id,user.id,call_id(tool_call_id),tool,arguments={},
                  authorization_status='denied',execution_status='denied')
    if audit is None:
        return {'ok':False,'tool_name':tool.name if tool else 'unknown','data':None,
                'error':{'code':'DUPLICATE_CALL','message':'该调用已处理'},'duration_ms':0}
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
        from app.services.system_logs import emit_event
        from app.agent.retrieval_details import current
        step = current.get()
        if step and code and not step.error_detail:
            step.set_error(code=code)
        emit_event('tool','dispatch_result','denied' if code in ('NOT_FOUND','FORBIDDEN','INVALID_ARGUMENTS')
                   else 'timed_out' if code=='TOOL_TIMEOUT' else status,
                   run_id=run_id,tool_call_id=tool_call_id,tool=tool.name if tool else 'unknown',
                   step_id=step.id if step else None,cause_event_id=(step.error_detail or {}).get('event_id') if step else None,
                   code=code,duration_ms=duration)
        return {'ok': code is None, 'tool_name': name, 'data': data,
                'error': None if code is None else {'code': code, 'message': message},
                'duration_ms': duration}

    if tool is None or not tool.enabled:
        return finish('UNKNOWN_TOOL', '工具不存在或不可用')
    if tool.internal or tool.risk_level == 'write':
        return finish('FORBIDDEN', '该工具不能通过普通工具调用执行')
    roles = {role.role_code for role in user.roles}
    schema = tool.admin_input_schema if 'admin' in roles and tool.admin_input_schema else tool.input_schema
    try:
        parsed = schema.model_validate(arguments)
    except (ValidationError, TypeError, ValueError):
        return finish('INVALID_ARGUMENTS', '工具参数无效')
    audit.arguments = {key: value for key, value in parsed.model_dump().items()
                       if key in {'instance_id', 'user_id', 'tail_lines', 'limit'} and type(value) is int}
    if tool.allowed_roles == frozenset({'admin'}):
        audit.arguments.update({k:v for k,v in parsed.model_dump(exclude_none=True).items()
            if k in ('namespace','kind','name','uid','container','pod_name','source','hours','page','previous','operation_id')
            and (type(v) in (int,bool) or (isinstance(v,str) and not v.startswith('sk-') and re.fullmatch(r'[A-Za-z0-9_.-]{1,253}',v)))})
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
    except LookupError:
        return finish('NOT_FOUND','目标不存在、已变化或不在可见范围')
    except ModelConfigError:
        return finish('MODEL_CONFIG', '知识库检索需要配置可用的个人重排序模型')
    except PermissionError:
        return finish('FORBIDDEN', '没有权限访问该资源')
    except Exception as exc:
        from app.agent.retrieval_details import current
        if current.get():
            current.get().set_error(exc, code='TOOL_ERROR')
        return finish('TOOL_ERROR', '查询暂时不可用')
    return finish(None, None, data)
