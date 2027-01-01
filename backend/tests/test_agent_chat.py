import asyncio
import unittest
from unittest.mock import MagicMock, patch
from langchain_core.messages import AIMessageChunk, SystemMessage
from app.agent.chat import RunCancelled, _run, event_stream
from app.agent.tools.platform import build_registry


class ChatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from unittest.mock import AsyncMock
        client = MagicMock(aclose=AsyncMock())
        self.enterContext(patch('app.core.model_transport.checked_clients', return_value=(MagicMock(), client)))
        self.enterContext(patch('app.agent.chat._saved_message_time', return_value=None))
        self.enterContext(patch('app.agent.chat._bound_llm')).return_value.endpoint = 'https://offline.example/v1'
        self.enterContext(patch('app.agent.chat._set_prompt_version'))
        self.enterContext(patch('app.agent.chat.route', return_value=()))

    async def test_event_stream_encodes_json_and_stops(self):
        queue = asyncio.Queue()
        await queue.put(('message_delta', {'content': '你好\n世界'}))
        await queue.put(None)
        parts = [item async for item in event_stream(queue)]
        self.assertEqual(len(parts), 1)
        self.assertIn('event: message_delta\n', parts[0])
        self.assertIn('你好\\n世界', parts[0])

    async def test_event_stream_serializes_approval_expiry(self):
        from datetime import datetime
        queue = asyncio.Queue()
        await queue.put(('approval_required', {'expires_at': datetime(2026, 12, 12, 12, 0)}))
        await queue.put(None)
        parts = [item async for item in event_stream(queue)]
        self.assertIn('2026-12-12T12:00:00', parts[0])

    @patch('app.agent.chat._finish', return_value=False)
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', side_effect=RuntimeError('unavailable'))
    async def test_persistence_failure_is_reported_as_error(self, context, trace, finish):
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = []
        while not queue.empty():
            item = queue.get_nowait()
            if item:
                events.append(item)
        self.assertEqual(events[-1][0], 'error')
        self.assertEqual(events[-1][1]['code'], 'PERSISTENCE_ERROR')

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'user'}, [('user', 'hi')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_model_chunks_are_sent_once_in_order(self, model_class, context, trace, cancel, finish):
        model = MagicMock()
        async def stream(messages):
            yield AIMessageChunk(content='an')
            yield AIMessageChunk(content='swer', usage_metadata={'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7})
        model.astream.side_effect = stream
        model_class.return_value.bind_tools.return_value = model
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = []
        while not queue.empty():
            item = queue.get_nowait()
            if item:
                events.append(item)
        self.assertEqual([event[1]['content'] for event in events if event[0] == 'message_delta'], ['an', 'swer'])
        self.assertEqual(events[-1][0], 'run_completed')
        self.assertEqual(finish.call_args.args[4], 'answer')
        self.assertIsNone(finish.call_args.args[6])
        messages = model.astream.call_args.args[0]
        self.assertIsInstance(messages[0], SystemMessage)
        self.assertIn('【当前请求的服务端权限上下文】', messages[0].content)
        self.assertIn('当前账号角色：普通用户', messages[0].content)
        schemas = model_class.return_value.bind_tools.call_args.args[0]
        self.assertLessEqual({item['function']['name'] for item in schemas},
                         {tool.name for tool in build_registry().visible({'user'})})
        self.assertNotIn('get_cluster_overview', {item['function']['name'] for item in schemas})

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'admin'}, [('user', '查询集群状态')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_admin_context_and_schemas_use_visible_tools(self, model_class, context, trace, cancel, finish):
        model = MagicMock()
        async def stream(messages):
            yield AIMessageChunk(content='answer')
        model.astream.side_effect = stream
        model_class.return_value.bind_tools.return_value = model
        await _run(1, 'conversation', 'run', asyncio.Queue())
        messages = model.astream.call_args.args[0]
        self.assertIsInstance(messages[0], SystemMessage)
        self.assertIn('当前账号角色：管理员', messages[0].content)
        schemas = model_class.return_value.bind_tools.call_args.args[0]
        self.assertLessEqual({item['function']['name'] for item in schemas},
                         {tool.name for tool in build_registry().visible({'admin'})})
        self.assertIn('get_cluster_overview', {item['function']['name'] for item in schemas})

    @patch('app.agent.chat._dispatch', return_value={'ok': True, 'data': {}})
    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'user'}, [('user', 'hi')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_partial_model_view_matches_persistence_and_sse(self, model_class, context, trace, cancel, finish, dispatch):
        from app.core.config import settings
        dispatch.return_value = dict(ok=True,tool_name="list_my_instances",
            data=[dict(id=i,name=f"instance-{i}") for i in range(300)])
        model = MagicMock()
        calls = 0

        async def stream(messages):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield AIMessageChunk(content="",tool_call_chunks=[
                    dict(name="list_my_instances",args="{}",id="read-1",index=0)])
            else:
                yield AIMessageChunk(content="部分实例")

        model.astream.side_effect = stream
        model_class.return_value.bind_tools.return_value = model
        queue = asyncio.Queue()
        with patch.object(settings,"internal_budget_tool_results_tokens",500):
            await _run(1,"conversation","run",queue)
        terminal = [item for item in queue._queue if item][-1]
        self.assertEqual(terminal[0],"run_completed",terminal)
        self.assertEqual(terminal[1]["status"],"partial")
        self.assertEqual(finish.call_args.args[3],"partial")
        self.assertTrue(terminal[1]["result_summary"]["notices"])
        self.assertEqual(dispatch.call_count,1)

    @patch('app.agent.chat._dispatch', return_value={'ok': True, 'data': {}})
    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'user'}, [('user', 'hi')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_tool_then_answer_leaves_accounting_to_requests(self, model_class, context, trace, cancel, finish, dispatch):
        model = MagicMock()
        calls = 0
        async def stream(messages):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield AIMessageChunk(content='', tool_call_chunks=[{'name': 'list_my_instances', 'args': '{}',
                    'id': 'call-1', 'index': 0}], usage_metadata={'input_tokens': 3, 'output_tokens': 1, 'total_tokens': 4})
            else:
                yield AIMessageChunk(content='答')
                yield AIMessageChunk(content='案', usage_metadata={'input_tokens': 4, 'output_tokens': 2, 'total_tokens': 6})
        model.astream.side_effect = stream
        model_class.return_value.bind_tools.return_value = model
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = [item for item in list(queue._queue) if item]
        self.assertEqual([data['content'] for event, data in events if event == 'message_delta'], ['答', '案'])
        self.assertIn('tool_completed', [event for event, data in events])
        self.assertEqual(finish.call_args.args[4], '答案')
        self.assertIsNone(finish.call_args.args[6])
        self.assertEqual(events[-1][0], 'run_completed')

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'user'}, [('user', 'hi')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_delta_arrives_before_model_finishes(self, model_class, context, trace, cancel, finish):
        release = asyncio.Event()
        model = MagicMock()
        async def stream(messages):
            yield AIMessageChunk(content='first')
            await release.wait()
            yield AIMessageChunk(content='second')
        model.astream.side_effect = stream
        model_class.return_value.bind_tools.return_value = model
        queue = asyncio.Queue()
        task = asyncio.create_task(_run(1, 'conversation', 'run', queue))
        try:
            while True:
                event, data = await asyncio.wait_for(queue.get(), timeout=5)
                if event == 'message_delta':
                    break
            self.assertEqual(data['content'], 'first')
            self.assertFalse(task.done())
        finally:
            release.set()
            await task

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', side_effect=RunCancelled())
    async def test_cancelled_run_is_persisted_and_emits_cancel_event(self, context, trace, finish):
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = [item for item in list(queue._queue) if item]
        self.assertEqual(events[-1][0], 'run_cancelled')
        self.assertEqual(finish.call_args.args[3], 'cancelled')

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', side_effect=TimeoutError())
    async def test_timeout_emits_error(self, context, trace, finish):
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = [item for item in list(queue._queue) if item]
        self.assertEqual(events[-1][1]['code'], 'RUN_TIMEOUT')


class ApprovalChatTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch('app.agent.chat._bound_llm')).return_value.endpoint = 'https://offline.example/v1'
        from unittest.mock import AsyncMock
        client = MagicMock(aclose=AsyncMock())
        self.enterContext(patch('app.core.model_transport.checked_clients', return_value=(MagicMock(), client)))
        self.enterContext(patch('app.agent.chat._saved_message_time', return_value=None))
        self.enterContext(patch('app.agent.chat.route', return_value=('image_build',)))
        self.enterContext(patch('app.agent.chat.settings.image_build_enabled', True))

    @patch('app.agent.chat._set_prompt_version')
    @patch('app.agent.operation_workflow.prepare_agent_operation', return_value={'ok': True, 'operation_id': 'op-1'})
    @patch('app.agent.chat._pause_for_approval', return_value={'run_id': 'run', 'operation_id': 'op-1', 'approval_status': 'pending'})
    @patch('app.agent.chat._finish')
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'admin'}, [('user', '构建镜像')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_approval_is_emitted_only_after_saved_interrupt(self, model_class, context, trace, cancel, finish, pause, prepare, prompt_version):
        from langgraph.checkpoint.memory import InMemorySaver
        model = MagicMock()
        async def stream(messages):
            yield AIMessageChunk(content='', tool_calls=[{'name': 'prepare_image_build', 'args': {}, 'id': 'call-1'}])
        model.astream.side_effect = stream
        model_class.return_value.bind_tools.return_value = model
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue, InMemorySaver())
        events = [item for item in list(queue._queue) if item]
        self.assertEqual(events[-1][0], 'approval_required')
        self.assertEqual(events[-1][1]['operation_id'], 'op-1')
        pause.assert_called_once()
        finish.assert_not_called()
        self.assertNotIn('run_completed', [event for event, _ in events])
