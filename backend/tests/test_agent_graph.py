import unittest
from unittest.mock import AsyncMock
from langchain_core.messages import AIMessageChunk, HumanMessage
from app.agent.graph import build_graph
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command


class FakeModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = 0

    async def astream(self, messages):
        self.calls += 1
        for chunk in next(self.responses):
            yield chunk


class AgentGraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_batch_only_dispatches_reads_and_defers_plan(self):
        read = {'name': 'list_my_instances', 'args': {}, 'id': 'read'}
        write = {'name': 'plan_instance_operations', 'args': {}, 'id': 'plan'}
        model = FakeModel([AIMessageChunk(content='', tool_calls=[write, read])], [AIMessageChunk(content='done')])
        dispatch = AsyncMock(return_value={'ok': True, 'data': [{'id': 2}]})
        prepare = AsyncMock()
        graph = build_graph(model, dispatch, max_iterations=3, max_tool_calls=3,
                            write_tools={write['name']}, prepare_operation=prepare)
        result = await graph.ainvoke({'messages': [HumanMessage(content='stop')]})
        dispatch.assert_awaited_once()
        self.assertEqual(dispatch.await_args.args[0]['id'], 'read')
        prepare.assert_not_awaited()
        self.assertIn('WRITE_DEFERRED', result['messages'][2].content)
        self.assertEqual(result['messages'][3].tool_call_id, 'read')

    async def test_write_interrupt_resumes_with_same_operation_id(self):
        call = AIMessageChunk(content='', tool_calls=[{'name': 'start_instance', 'args': {'instance_id': 1}, 'id': 'id-1'}])
        prepare = AsyncMock(return_value={'operation_id': 'operation-1'})
        execute = AsyncMock(return_value={'ok': True, 'message': 'accepted'})
        graph = build_graph(FakeModel([call]), AsyncMock(), max_iterations=3, max_tool_calls=3,
            write_tools={'start_instance'}, prepare_operation=prepare, execute_approved=execute,
            checkpointer=InMemorySaver())
        config = {'configurable': {'thread_id': 'run-1'}}
        initial = {'messages': [HumanMessage(content='start')], 'iterations': 0, 'tool_count': 0}
        _ = [event async for event in graph.astream(initial, config, stream_mode='updates', durability='sync')]
        state = await graph.aget_state(config)
        self.assertEqual(state.tasks[0].interrupts[0].value['operation_id'], 'operation-1')
        execute.assert_not_awaited()
        _ = [event async for event in graph.astream(Command(resume='operation-1'), config,
                                                    stream_mode='updates', durability='sync')]
        execute.assert_awaited_once_with('operation-1')
    async def run_graph(self, model, dispatcher, **kwargs):
        graph = build_graph(model, dispatcher, max_iterations=kwargs.get('max_iterations', 3),
                            max_tool_calls=kwargs.get('max_tool_calls', 3), on_token=kwargs.get('on_token'))
        return await graph.ainvoke({'messages': [HumanMessage(content='hello')], 'iterations': 0, 'tool_count': 0})

    async def test_streams_and_aggregates_text_and_usage(self):
        model = FakeModel([AIMessageChunk(content='hel'), AIMessageChunk(content='lo',
            usage_metadata={'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7})])
        callback, dispatcher = AsyncMock(), AsyncMock()
        result = await self.run_graph(model, dispatcher, on_token=callback)
        self.assertEqual([call.args[0] for call in callback.await_args_list], ['hel', 'lo'])
        self.assertEqual(result['messages'][-1].content, 'hello')
        self.assertEqual(result['messages'][-1].usage_metadata['total_tokens'], 7)
        dispatcher.assert_not_awaited()

    async def test_tool_chunks_are_merged_and_model_continues(self):
        model = FakeModel([
            AIMessageChunk(content='', tool_call_chunks=[{'name': 'query', 'args': '{"x":', 'id': 'id-1', 'index': 0}]),
            AIMessageChunk(content='', tool_call_chunks=[{'name': None, 'args': '1}', 'id': None, 'index': 0}])],
            [AIMessageChunk(content='an'), AIMessageChunk(content='swer')])
        dispatcher, callback = AsyncMock(return_value={'ok': True, 'data': {}}), AsyncMock()
        result = await self.run_graph(model, dispatcher, on_token=callback)
        self.assertEqual(dispatcher.await_args.args[0]['name'], 'query')
        self.assertEqual(dispatcher.await_args.args[0]['args'], {'x': 1})
        self.assertEqual(dispatcher.await_args.args[0]['id'], 'id-1')
        self.assertEqual(result['messages'][-1].content, 'answer')
        self.assertEqual([c.args[0] for c in callback.await_args_list], ['an', 'swer'])

    async def test_only_visible_text_blocks_are_sent(self):
        model = FakeModel([AIMessageChunk(content=[{'type': 'reasoning', 'text': 'private'},
                                                    {'type': 'text', 'text': 'visible'}])])
        callback = AsyncMock()
        await self.run_graph(model, AsyncMock(), on_token=callback)
        callback.assert_awaited_once_with('visible')

    async def test_limits_and_denied_tool(self):
        call = AIMessageChunk(content='', tool_calls=[{'name': 'query', 'args': {}, 'id': 'id-1'}])
        for limits in ({'max_tool_calls': 0}, {'max_iterations': 1}):
            dispatcher = AsyncMock()
            result = await self.run_graph(FakeModel([call]), dispatcher, **limits)
            self.assertTrue(result['limit_reached'])
            dispatcher.assert_not_awaited()
        model = FakeModel([call])
        result = await self.run_graph(model, AsyncMock(return_value={'ok': False, 'error': {'code': 'FORBIDDEN'}}))
        self.assertEqual(model.calls, 1)
        self.assertIn('权限', result['messages'][-1].content)
