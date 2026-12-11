import unittest
from unittest.mock import AsyncMock
from langchain_core.messages import AIMessage, HumanMessage
from app.agent.graph import build_graph


class AgentGraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_answer_does_not_execute_tool(self):
        model = AsyncMock()
        model.ainvoke.return_value = AIMessage(content='ready')
        dispatcher = AsyncMock()
        graph = build_graph(model, dispatcher, max_iterations=3, max_tool_calls=3)
        result = await graph.ainvoke({'messages': [HumanMessage(content='hello')], 'iterations': 0, 'tool_count': 0})
        self.assertEqual(result['messages'][-1].content, 'ready')
        dispatcher.assert_not_awaited()

    async def test_tool_call_uses_dispatcher_and_returns_to_model(self):
        model = AsyncMock()
        model.ainvoke.side_effect = [AIMessage(content='', tool_calls=[{'name': 'query', 'args': {}, 'id': 'id-1'}]),
                                   AIMessage(content='answer')]
        dispatcher = AsyncMock(return_value={'ok': True, 'data': {'count': 1}})
        graph = build_graph(model, dispatcher, max_iterations=3, max_tool_calls=3)
        result = await graph.ainvoke({'messages': [HumanMessage(content='query')], 'iterations': 0, 'tool_count': 0})
        self.assertEqual(result['messages'][-1].content, 'answer')
        dispatcher.assert_awaited_once()

    async def test_tool_call_limit_stops_without_dispatch(self):
        model = AsyncMock()
        model.ainvoke.return_value = AIMessage(content='', tool_calls=[{'name': 'query', 'args': {}, 'id': 'id-1'}])
        dispatcher = AsyncMock()
        graph = build_graph(model, dispatcher, max_iterations=3, max_tool_calls=0)
        result = await graph.ainvoke({'messages': [HumanMessage(content='query')], 'iterations': 0, 'tool_count': 0})
        self.assertTrue(result['limit_reached'])
        dispatcher.assert_not_awaited()

    async def test_denied_tool_is_not_retried(self):
        model = AsyncMock()
        model.ainvoke.return_value = AIMessage(content='', tool_calls=[{'name': 'query', 'args': {}, 'id': 'id-1'}])
        dispatcher = AsyncMock(return_value={'ok': False, 'error': {'code': 'FORBIDDEN'}})
        graph = build_graph(model, dispatcher, max_iterations=3, max_tool_calls=3)
        result = await graph.ainvoke({'messages': [HumanMessage(content='query')], 'iterations': 0, 'tool_count': 0})
        self.assertEqual(model.ainvoke.await_count, 1)
        self.assertIn('权限', result['messages'][-1].content)
