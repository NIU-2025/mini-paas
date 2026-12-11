import json
from typing import Annotated, Any, TypedDict
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    iterations: int
    tool_count: int
    limit_reached: bool
    stop_reason: str


def build_graph(model, dispatch_tool, *, max_iterations: int, max_tool_calls: int, check_cancel=None):
    async def call_model(state: AgentState):
        if check_cancel:
            await check_cancel()
        message = await model.ainvoke(state['messages'])
        return {'messages': [message], 'iterations': state.get('iterations', 0) + 1}

    def route(state: AgentState):
        calls = state['messages'][-1].tool_calls
        if not calls:
            return END
        if state['iterations'] >= max_iterations or state.get('tool_count', 0) + len(calls) > max_tool_calls:
            return 'limit'
        return 'tools'

    async def tools(state: AgentState):
        calls = state['messages'][-1].tool_calls
        messages = []
        stop_reason = ''
        for call in calls:
            if check_cancel:
                await check_cancel()
            result = await dispatch_tool(call)
            code = (result.get('error') or {}).get('code')
            if code in ('FORBIDDEN', 'INVALID_ARGUMENTS'):
                stop_reason = code
            messages.append(ToolMessage(content=json.dumps(result, ensure_ascii=False, default=str), tool_call_id=call['id']))
        return {'messages': messages, 'tool_count': state.get('tool_count', 0) + len(calls), 'stop_reason': stop_reason}

    async def blocked(state: AgentState):
        message = '没有权限访问该资源。' if state['stop_reason'] == 'FORBIDDEN' else '查询参数无效，请调整问题后重试。'
        return {'messages': [AIMessage(content=message)]}

    async def limit(state: AgentState):
        calls = state['messages'][-1].tool_calls
        results = [ToolMessage(content='已达到工具调用或迭代上限', tool_call_id=call['id']) for call in calls]
        return {'messages': [*results, AIMessage(content='本次查询已达到执行上限，请缩小问题范围后重试。')],
                'limit_reached': True}

    builder = StateGraph(AgentState)
    builder.add_node('model', call_model)
    builder.add_node('tools', tools)
    builder.add_node('limit', limit)
    builder.add_node('blocked', blocked)
    builder.add_edge(START, 'model')
    builder.add_conditional_edges('model', route, {'tools': 'tools', 'limit': 'limit', END: END})
    builder.add_conditional_edges('tools', lambda state: 'blocked' if state.get('stop_reason') else 'model',
                                  {'blocked': 'blocked', 'model': 'model'})
    builder.add_edge('blocked', END)
    builder.add_edge('limit', END)
    return builder.compile()
