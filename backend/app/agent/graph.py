import asyncio
import json
from contextlib import aclosing
from typing import Annotated, TypedDict
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.messages.utils import message_chunk_to_message
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import interrupt
from app.services.personal_model_config import ModelConfigError


class RunCancelled(Exception):
    pass


async def parallel_reads(calls, dispatch_tool, limit, check_cancel=None):
    semaphore = asyncio.Semaphore(max(1, min(limit, 3)))

    async def execute(call):
        async with semaphore:
            if check_cancel:
                await check_cancel()
            try:
                return await dispatch_tool(call)
            except (RunCancelled, ModelConfigError):
                raise
            except Exception as exc:
                timeout = isinstance(exc, TimeoutError)
                return {'ok': False, 'tool_name': call['name'], 'data': None,
                        'error': {'code': 'TOOL_TIMEOUT' if timeout else 'TOOL_ERROR',
                                  'message': '工具查询超时' if timeout else '查询暂时不可用'}}

    tasks = [asyncio.create_task(execute(call)) for call in calls]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    iterations: int
    tool_count: int
    last_tool_batch: int
    knowledge_finished: bool
    limit_reached: bool
    stop_reason: str
    plan_id: str
    operation_id: str
    pending_tool_call_id: str
    operation_result: dict


def visible_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(block if isinstance(block, str) else block.get('text', '')
                       for block in content if isinstance(block, str) or
                       (isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str)))
    return ''


def build_graph(model, dispatch_tool, *, max_iterations: int, max_tool_calls: int, check_cancel=None, on_token=None,
                parallel_limit=3, budget_results=None, write_tools=(), prepare_operation=None, execute_approved=None, checkpointer=None,
                final_knowledge=None, plan_knowledge=None, audit_rejection=None, coordinator=None):
    async def call_model(state: AgentState):
        if coordinator and getattr(coordinator,'immediate',None):
            return {'messages':[AIMessage(content=coordinator.immediate)]}
        if check_cancel:
            await check_cancel()
        combined = None
        async with aclosing(model.astream(state['messages'])) as stream:
            async for chunk in stream:
                combined = chunk if combined is None else combined + chunk
                text = visible_text(chunk.content)
                if text and on_token:
                    await on_token(text)
        if combined is None:
            raise RuntimeError('model returned an empty stream')
        message = message_chunk_to_message(combined)
        if coordinator and not message.tool_calls and coordinator.outstanding:
            message = AIMessage(content='',tool_calls=coordinator.outstanding)
            coordinator.outstanding = []
        from app.agent.tools.audit import call_id
        for call in message.tool_calls:
            call['id'] = call_id(call.get('id'))
        if audit_rejection:
            for call in message.invalid_tool_calls:
                await audit_rejection({'name':call.get('name') or 'unknown',
                                       'id':call_id(call.get('id'))}, 'INVALID_ARGUMENTS')
        return {'messages': [message], 'iterations': state.get('iterations', 0) + 1}

    def route(state: AgentState):
        calls = state['messages'][-1].tool_calls
        if not calls:
            return END
        if state['iterations'] >= max_iterations or state.get('tool_count', 0) + len(calls) > max_tool_calls:
            return 'limit'
        if any(call['name'] in write_tools for call in calls):
            if any(call['name'] not in write_tools for call in calls):
                return 'tools'
            if len(calls) != 1 or not prepare_operation or not execute_approved or not checkpointer:
                return 'reject_mixed'
            return 'prepare_operation'
        return 'tools'

    async def tools(state: AgentState):
        if not coordinator:
            return await batch(state)
        messages = []
        current = state
        iterations = state.get('iterations', 0)
        while True:
            if check_cancel:
                await check_cancel()
            update = await batch(current)
            messages.extend(update['messages'])
            iterations += 1
            remaining = max_tool_calls - update['tool_count'] if iterations < max_iterations else 0
            calls, answer = coordinator.advance(remaining, update['stop_reason'])
            if answer:
                messages.append(AIMessage(content=answer))
            if not calls:
                return {**update, 'messages': messages, 'iterations': iterations}
            if len(calls)>remaining or any(c['name'] in write_tools for c in calls):
                raise RuntimeError('invalid read continuation')
            request = AIMessage(content='',tool_calls=calls)
            messages.append(request)
            current = {**update,'messages':[request]}

    async def batch(state: AgentState):
        calls = state['messages'][-1].tool_calls
        messages = []
        stop_reason = ''
        reads = [call for call in calls if call['name'] not in write_tools]
        results = await parallel_reads(reads, dispatch_tool, parallel_limit, check_cancel)
        if coordinator:
            coordinator.consume(reads,results)
        if budget_results:
            results = budget_results(results, reads)
        responses = iter(results)
        for call in calls:
            if call['name'] in write_tools:
                if audit_rejection:
                    await audit_rejection(call,'WRITE_DEFERRED')
                result = {'ok': False, 'status': 'deferred', 'error': {'code': 'WRITE_DEFERRED',
                    'message': '未产生写操作，请依据本轮只读结果，单独重新提交完整操作计划。'}}
            else:
                result = next(responses)
            code = (result.get('error') or {}).get('code')
            if isinstance(result.get('data'),dict) and result['data'].get('status')=='forbidden':
                code = 'FORBIDDEN'
            if stop_reason != 'FORBIDDEN' and code in ('FORBIDDEN', 'INVALID_ARGUMENTS'):
                stop_reason = code
            messages.append(ToolMessage(content=json.dumps(result, ensure_ascii=False, default=str,sort_keys=True,separators=(',',':')), tool_call_id=call['id'], name=call['name']))
        return {'messages': messages, 'last_tool_batch': len(calls), 'tool_count': state.get('tool_count', 0) + len(calls), 'stop_reason': stop_reason}

    async def plan_more_knowledge(state: AgentState):
        if state.get('tool_count', 0) >= max_tool_calls:
            return {'knowledge_finished': True}
        calls = await plan_knowledge(state['messages'])
        if not calls or any(c['name'] not in ('search_knowledge', 'get_report_metrics') for c in calls):
            return {'knowledge_finished': True}
        if state.get('tool_count', 0) + len(calls) > max_tool_calls:
            return {'knowledge_finished': True}
        return {'messages': [AIMessage(content='', tool_calls=calls)], 'knowledge_finished': False}

    async def answer_knowledge(state: AgentState):
        return {'messages': [AIMessage(content=await final_knowledge(state['messages']))]}

    async def blocked(state: AgentState):
        message = '没有权限访问该资源。' if state['stop_reason'] == 'FORBIDDEN' else '查询参数无效，请调整问题后重试。'
        return {'messages': [AIMessage(content=message)]}

    async def user_count_answer(state: AgentState):
        result = json.loads(state['messages'][-1].content)
        if not result.get('ok'):
            code = (result.get('error') or {}).get('code')
            text = '没有权限查看平台用户总数。' if code == 'FORBIDDEN' else '平台用户总数查询失败，请稍后重试。'
        else:
            data = result.get('data') or {}
            count, collected = data.get('total'), data.get('collected_at')
            text = (f'平台当前共有 {count} 个用户（包含所有用户状态，数据来源 MySQL，查询时间 {collected}）。'
                    if type(count) is int and count >= 0 and isinstance(collected, str)
                    else '平台用户总数查询失败，请稍后重试。')
        return {'messages': [AIMessage(content=text)]}

    async def limit(state: AgentState):
        calls = state['messages'][-1].tool_calls
        if audit_rejection:
            for call in calls:
                await audit_rejection(call,'LIMIT')
        results = [ToolMessage(content='已达到工具调用或迭代上限', tool_call_id=call['id']) for call in calls]
        return {'messages': [*results, AIMessage(content='本次查询已达到执行上限，请缩小问题范围后重试。')],
                'limit_reached': True}

    async def reject_mixed(state: AgentState):
        calls = state['messages'][-1].tool_calls
        if audit_rejection:
            for call in calls:
                await audit_rejection(call,'WRITE_UNAVAILABLE')
        results = [ToolMessage(content='未产生写操作。请将实例操作合并到同一个计划，镜像构建和平台操作需逐项单独申请。', tool_call_id=call['id']) for call in calls]
        return {'stop_reason':'WRITE_UNAVAILABLE','messages': [*results, AIMessage(content='未提交写操作，请确认审批服务可用，实例操作需合并为一个计划，镜像构建和平台操作逐项单独申请。')]}

    async def prepare_write(state: AgentState):
        call = state['messages'][-1].tool_calls[0]
        result = await prepare_operation(call)
        if result.get('plan_id'):
            return {'plan_id': result['plan_id'], 'pending_tool_call_id': call['id']}
        if not result.get('operation_id'):
            return {'operation_result': result, 'pending_tool_call_id': call['id']}
        return {'operation_id': result['operation_id'], 'pending_tool_call_id': call['id']}

    def route_prepared(state: AgentState):
        return 'wait_approval' if state.get('operation_id') or state.get('plan_id') else 'finalize'

    async def wait_approval(state: AgentState):
        if state.get('plan_id'):
            interrupt({'plan_id': state['plan_id']})
            return {}
        interrupt({'operation_id': state['operation_id']})
        return {}

    async def execute_write(state: AgentState):
        # The callback must load and authorize the immutable MySQL snapshot itself.
        return {'operation_result': await execute_approved(state['operation_id'])}

    async def finalize(state: AgentState):
        result = state.get('operation_result') or {'ok': False, 'message': '操作未执行'}
        text = result.get('message') or ('操作已受理，实际状态请查看操作记录。' if result.get('ok') else '操作未执行。')
        if result.get('code') == 'RESOURCE_QUOTA_INSUFFICIENT' and isinstance(result.get('details'), list):
            parts = [f"{item.get('resource')}：需要 {item.get('requested')}{item.get('unit', '')}，剩余 {item.get('available')}{item.get('unit', '')}"
                     for item in result['details'] if isinstance(item, dict)]
            if parts:
                text += '：' + '；'.join(parts)
        return {'messages': [ToolMessage(content=json.dumps(result, ensure_ascii=False, default=str),
                                        tool_call_id=state['pending_tool_call_id']), AIMessage(content=text)]}

    builder = StateGraph(AgentState)
    builder.add_node('model', call_model)
    builder.add_node('tools', tools)
    builder.add_node('limit', limit)
    builder.add_node('blocked', blocked)
    builder.add_node('user_count_answer', user_count_answer)
    builder.add_edge('user_count_answer', END)
    if final_knowledge:
        builder.add_node('knowledge_answer', answer_knowledge)
        if plan_knowledge:
            builder.add_node('knowledge_planner', plan_more_knowledge)
            builder.add_conditional_edges('knowledge_planner', lambda state: 'knowledge_answer' if state.get('knowledge_finished') else 'tools',
                                          {'knowledge_answer': 'knowledge_answer', 'tools': 'tools'})
    builder.add_node('reject_mixed', reject_mixed)
    builder.add_node('prepare_operation', prepare_write)
    builder.add_node('wait_approval', wait_approval)
    builder.add_node('execute_approved', execute_write)
    builder.add_node('finalize', finalize)
    # A server-seeded knowledge call uses the same limits and audited tool node as model calls.
    def start(state: AgentState):
        last = state['messages'][-1] if state.get('messages') else None
        if coordinator and isinstance(last, AIMessage):
            return route(state)
        if isinstance(last, AIMessage) and len(last.tool_calls) == 1 and last.tool_calls[0]['name'] in ('search_knowledge','get_platform_user_count','get_log_event_detail','diagnose_agent_run'):
            return route(state)
        return 'model'

    builder.add_conditional_edges(START, start, {'model': 'model', 'tools': 'tools', 'limit': 'limit'})
    builder.add_conditional_edges('model', route, {'tools': 'tools', 'limit': 'limit',
        'reject_mixed': 'reject_mixed', 'prepare_operation': 'prepare_operation', END: END})
    def after_tools(state):
        if coordinator and isinstance(state['messages'][-1],AIMessage):
            return END
        if isinstance(state['messages'][-1], ToolMessage) and state['messages'][-1].name == 'get_platform_user_count':
            return 'user_count_answer'
        if state.get('stop_reason')=='FORBIDDEN':
            return 'blocked'
        if final_knowledge and any(isinstance(m, ToolMessage) and m.name == 'search_knowledge'
                                   for m in state['messages'][-state.get('last_tool_batch', 0):]):
            return 'knowledge_planner' if plan_knowledge else 'knowledge_answer'
        return 'blocked' if state.get('stop_reason') else 'model'
    destinations = {END: END, 'blocked': 'blocked', 'model': 'model', 'user_count_answer': 'user_count_answer'}
    if final_knowledge:
        destinations['knowledge_answer'] = 'knowledge_answer'
        if plan_knowledge:
            destinations['knowledge_planner'] = 'knowledge_planner'
        builder.add_edge('knowledge_answer', END)
    builder.add_conditional_edges('tools', after_tools, destinations)
    builder.add_edge('blocked', END)
    builder.add_edge('limit', END)
    builder.add_edge('reject_mixed', END)
    builder.add_conditional_edges('prepare_operation', route_prepared, {'wait_approval': 'wait_approval', 'finalize': 'finalize'})
    builder.add_conditional_edges('wait_approval', lambda state: END if state.get('plan_id') else 'execute_approved',
                                  {END: END, 'execute_approved': 'execute_approved'})
    builder.add_edge('execute_approved', 'finalize')
    builder.add_edge('finalize', END)
    return builder.compile(checkpointer=checkpointer)
