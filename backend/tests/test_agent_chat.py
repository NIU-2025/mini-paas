import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from langchain_core.messages import AIMessage, SystemMessage
from app.agent.chat import RunCancelled, _run, event_stream
from app.agent.tools.platform import build_registry


class ChatTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_stream_encodes_json_and_stops(self):
        queue = asyncio.Queue()
        await queue.put(('message_delta', {'content': '你好\n世界'}))
        await queue.put(None)
        parts = [item async for item in event_stream(queue)]
        self.assertEqual(len(parts), 1)
        self.assertIn('event: message_delta\n', parts[0])
        self.assertIn('你好\\n世界', parts[0])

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
    async def test_nonstreaming_model_response_is_sent_as_delta(self, model_class, context, trace, cancel, finish):
        model = MagicMock()
        model.ainvoke = AsyncMock(return_value=AIMessage(content='answer', usage_metadata={'input_tokens': 5, 'output_tokens': 2, 'total_tokens': 7}))
        model_class.return_value.bind_tools.return_value = model
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = []
        while not queue.empty():
            item = queue.get_nowait()
            if item:
                events.append(item)
        self.assertIn(('message_delta', {'content': 'answer'}), events)
        self.assertEqual(events[-1][0], 'run_completed')
        self.assertEqual(finish.call_args.args[6]['total_tokens'], 7)
        messages = model.ainvoke.await_args.args[0]
        self.assertIsInstance(messages[0], SystemMessage)
        self.assertIn('【当前请求的服务端权限上下文】', messages[0].content)
        self.assertIn('当前账号角色：普通用户', messages[0].content)
        schemas = model_class.return_value.bind_tools.call_args.args[0]
        self.assertEqual({item['function']['name'] for item in schemas},
                         {tool.name for tool in build_registry().visible({'user'})})
        self.assertNotIn('get_cluster_overview', {item['function']['name'] for item in schemas})

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat._check_cancel')
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', return_value=({'admin'}, [('user', '查询集群状态')], None, [], [], 0))
    @patch('app.agent.chat.ChatOpenAI')
    async def test_admin_context_and_schemas_use_visible_tools(self, model_class, context, trace, cancel, finish):
        model = MagicMock()
        model.ainvoke = AsyncMock(return_value=AIMessage(content='answer'))
        model_class.return_value.bind_tools.return_value = model
        await _run(1, 'conversation', 'run', asyncio.Queue())
        messages = model.ainvoke.await_args.args[0]
        self.assertIsInstance(messages[0], SystemMessage)
        self.assertIn('当前账号角色：管理员', messages[0].content)
        schemas = model_class.return_value.bind_tools.call_args.args[0]
        self.assertEqual({item['function']['name'] for item in schemas},
                         {tool.name for tool in build_registry().visible({'admin'})})
        self.assertIn('get_cluster_overview', {item['function']['name'] for item in schemas})

    @patch('app.agent.chat._finish', return_value=True)
    @patch('app.agent.chat.create_trace', return_value=None)
    @patch('app.agent.chat._context', side_effect=RunCancelled())
    async def test_cancelled_run_is_persisted_and_emits_cancel_event(self, context, trace, finish):
        queue = asyncio.Queue()
        await _run(1, 'conversation', 'run', queue)
        events = [item for item in list(queue._queue) if item]
        self.assertEqual(events[-1][0], 'run_cancelled')
        self.assertEqual(finish.call_args.args[3], 'cancelled')
