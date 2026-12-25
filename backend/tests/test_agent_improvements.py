import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from unittest.mock import AsyncMock

from app.agent.tools.platform import get_platform_user_count, build_registry, EmptyInput
from app.agent.tools.knowledge import GroundedStream, platform_user_question
from app.agent.titles import clean_title, save
from app.agent.runs import begin_run, fallback_conversation_title
from app.api.agent import _utc_time
from datetime import datetime, timedelta, timezone


class UserCountTests(unittest.TestCase):
    def user(self, roles, status='active'):
        return SimpleNamespace(status=status, roles=[SimpleNamespace(role_code=r) for r in roles])

    def test_count_all_users_and_zero(self):
        db = MagicMock()
        db.scalar.return_value = 0
        result = get_platform_user_count(db, self.user(['user', 'admin']), EmptyInput())
        self.assertEqual(result['total'], 0)
        self.assertEqual(result['source'], 'mysql')
        self.assertIn('count', str(db.scalar.call_args.args[0]).lower())

    def test_permission_and_visibility(self):
        for user in [self.user(['user']), self.user(['admin'], 'disabled')]:
            with self.assertRaises(PermissionError):
                get_platform_user_count(MagicMock(), user, EmptyInput())
        registry = build_registry()
        self.assertNotIn('get_platform_user_count', [t.name for t in registry.visible({'user'})])
        self.assertIn('get_platform_user_count', [t.name for t in registry.visible({'admin'})])

    def test_live_question_routing(self):
        for query in ['目前平台有几个用户？', '平台当前用户总数是多少？', '有多少个已注册用户？']:
            self.assertTrue(platform_user_question(query))
        self.assertFalse(platform_user_question('列出平台用户'))
        self.assertFalse(platform_user_question('平台现在有几个异常 Pod？'))
        self.assertFalse(platform_user_question('平台控制器总数是多少？'))


class TitleTests(unittest.TestCase):
    def test_first_question_persists_fallback_and_respects_manual_title(self):
        for state, expected in [('default', '会话3'), ('manual', '新对话')]:
            conversation = SimpleNamespace(id='c', user_id=5, title='新对话', title_state=state,
                                           status='active', active_run_id=None)
            db = MagicMock()
            db.scalars.side_effect = [SimpleNamespace(first=lambda: conversation),
                                      SimpleNamespace(first=lambda: None)]
            db.scalar.side_effect = [0, 3]
            with patch('app.agent.memory.remember_explicit'):
                _, created = begin_run(db, 5, 'c', 'request', '问题', 'model', 'version')
            self.assertTrue(created)
            self.assertEqual(conversation.title, expected)
            self.assertEqual(conversation.title_state, 'pending' if state == 'default' else 'manual')
            db.commit.assert_called_once()

    def test_negative_statement_does_not_carry_unrelated_citation(self):
        stream = GroundedStream('document', 'available', [{'source_id': 'K1', 'content': '无关内容'}])
        text = stream.feed('无法确认答案 [K1]\n')
        self.assertNotIn('[K1]', text)
        self.assertIn('无法确认', text)

    def test_fallback_counts_existing_user_conversations(self):
        db = MagicMock()
        for total in (3, 101):
            db.scalar.return_value = total
            self.assertEqual(fallback_conversation_title(db, 5), f'会话{total}')
        statement = str(db.scalar.call_args.args[0])
        self.assertIn('agent_conversations.user_id', statement)
        self.assertNotIn('agent_conversations.status', statement)

    def test_cleanup_and_limit(self):
        self.assertEqual(clean_title(' “查询\n实例” '), '查询 实例')
        self.assertEqual(len(clean_title('名' * 140)), 128)
        self.assertEqual(clean_title(None), '')

    def test_save_is_conditional_and_user_scoped(self):
        db = MagicMock()
        db.execute.return_value.rowcount = 0
        with patch('app.agent.titles.SessionLocal') as factory:
            factory.return_value.__enter__.return_value = db
            self.assertFalse(save(1, 'conversation', '标题'))
        statement = str(db.execute.call_args.args[0])
        self.assertIn('user_id', statement)
        self.assertIn('title_state', statement)

    def test_message_time_serializes_naive_and_aware_values_as_utc(self):
        self.assertEqual(_utc_time(datetime(2026, 1, 1)), '2026-01-01T00:00:00+00:00')
        value = datetime(2026, 1, 1, 8, tzinfo=timezone(timedelta(hours=8)))
        self.assertEqual(_utc_time(value), '2026-01-01T00:00:00+00:00')
        self.assertIsNone(_utc_time(None))


class CountGraphTests(unittest.IsolatedAsyncioTestCase):
    async def test_count_and_denial_do_not_depend_on_model_answer(self):
        from app.agent.graph import build_graph
        from langchain_core.messages import AIMessage
        initial = {'messages': [AIMessage(content='', tool_calls=[
            {'name': 'get_platform_user_count', 'args': {}, 'id': 'one'}])], 'iterations': 0, 'tool_count': 0}
        for result, expected in [
            ({'ok': True, 'data': {'total': 0, 'collected_at': '2026-01-01T00:00:00+00:00'}}, '0 个用户'),
            ({'ok': False, 'error': {'code': 'FORBIDDEN'}}, '没有权限'),
            ({'ok': False, 'error': {'code': 'TOOL_ERROR'}}, '查询失败'),
        ]:
            graph = build_graph(None, AsyncMock(return_value=result), max_iterations=3, max_tool_calls=3)
            state = await graph.ainvoke(initial)
            self.assertIn(expected, state['messages'][-1].content)
