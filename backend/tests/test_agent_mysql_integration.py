import os
import secrets
import unittest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from langchain_core.messages import AIMessageChunk
from app.agent.chat import _run
from app.api.admin_agent import metrics
from app.agent.tools.dispatcher import dispatch
from app.agent.tools.platform import build_registry
from app.agent.tools.registry import Tool, ToolRegistry
from app.agent.tools.platform import EmptyInput
from sqlalchemy import update
from sqlalchemy.orm import Session
from app.agent.runs import begin_run, finish_run
from app.db.session import engine
from app.models import Role, User
from app.models.agent import AgentConversation, AgentMemory, AgentMessage, AgentRun, AgentToolExecution


@unittest.skipUnless(os.environ.get('MINI_PAAS_MYSQL_TESTS') == '1', 'requires migrated local MySQL')
class AgentMySQLTests(unittest.TestCase):
    def setUp(self):
        self.connection = engine.connect()
        self.transaction = self.connection.begin()
        self.db = Session(bind=self.connection, join_transaction_mode='create_savepoint')
        name = 'test-' + secrets.token_hex(8)
        user = User(username=name, email=name + '@example.com', password_hash='test', status='active',
                    namespace_name=name, namespace_status='ready')
        self.db.add(user); self.db.flush(); self.user_id = user.id
        self.db.add(AgentConversation(id=secrets.token_hex(16), user_id=user.id, title='test', status='active'))
        self.db.flush()
        self.conversation_id = self.db.query(AgentConversation).filter_by(user_id=user.id).one().id

    def tearDown(self):
        self.db.close(); self.transaction.rollback(); self.connection.close()

    def test_run_and_explicit_memory_are_persisted_and_unlock(self):
        run, created = begin_run(self.db, self.user_id, self.conversation_id, secrets.token_hex(16),
                                 '记住：我更喜欢中文回答', 'test', 'version')
        run_id = run.id
        self.assertTrue(created)
        self.assertEqual(self.db.query(AgentMemory).filter_by(user_id=self.user_id).count(), 1)
        self.assertTrue(finish_run(self.db, self.user_id, self.conversation_id, run_id, 'succeeded', '好的'))
        self.assertIsNone(self.db.get(AgentConversation, self.conversation_id).active_run_id)
        self.assertEqual(self.db.get(AgentRun, run_id).status, 'succeeded')
        self.assertEqual(self.db.query(AgentMessage).filter_by(conversation_id=self.conversation_id).count(), 2)

    def test_chat_stream_persists_model_answer(self):
        run, _ = begin_run(self.db, self.user_id, self.conversation_id, secrets.token_hex(16), '你好', 'test', 'version')
        run_id = run.id
        model = MagicMock()
        async def stream(messages):
            yield AIMessageChunk(content='你好，')
            yield AIMessageChunk(content='测试完成')
        model.astream.side_effect = stream
        model_factory = MagicMock()
        model_factory.return_value.bind_tools.return_value = model
        def session_factory():
            return Session(bind=self.connection, join_transaction_mode='create_savepoint')
        async def execute():
            queue = asyncio.Queue()
            await _run(self.user_id, self.conversation_id, run_id, queue)
            result = []
            while not queue.empty():
                item = queue.get_nowait()
                if item: result.append(item)
            return result
        with patch('app.agent.chat.SessionLocal', side_effect=session_factory), \
             patch('app.agent.chat.ChatOpenAI', model_factory), \
             patch('app.agent.chat.create_trace', return_value=None):
            events = asyncio.run(execute())
        self.db.expire_all()
        self.assertEqual(events[-1][0], 'run_completed')
        self.assertEqual([event[1]['content'] for event in events if event[0] == 'message_delta'], ['你好，', '测试完成'])
        self.assertEqual(self.db.query(AgentMessage).filter_by(run_id=run_id, role='assistant').one().content, '你好，测试完成')

    def test_readonly_tool_audit_is_written_to_mysql(self):
        user = self.db.get(User, self.user_id)
        role = self.db.query(Role).filter_by(role_code='user').one()
        user.roles.append(role); self.db.flush()
        run, _ = begin_run(self.db, self.user_id, self.conversation_id, secrets.token_hex(16), '列出实例', 'test', 'v')
        tool = build_registry().get('list_my_instances')
        self.assertEqual(tool.handler(self.db, user, tool.input_schema()), [])
        result = dispatch(build_registry(), self.db, user, run.id, self.conversation_id, 'call-1', 'list_my_instances', {})
        self.assertTrue(result['ok'], result)
        audit = self.db.query(AgentToolExecution).filter_by(run_id=run.id).one()
        self.assertEqual(audit.execution_status, 'succeeded')
        self.assertEqual(audit.authorization_status, 'allowed')

    def test_tool_audit_can_be_persisted_independently_of_existing_instance_schema(self):
        user = self.db.get(User, self.user_id)
        user.roles.append(self.db.query(Role).filter_by(role_code='user').one()); self.db.flush()
        run, _ = begin_run(self.db, self.user_id, self.conversation_id, secrets.token_hex(16), 'test', 'test', 'v')
        registry = ToolRegistry()
        registry.register(Tool('test_read', 'read', EmptyInput, lambda db, user, args: {'ok': True}, frozenset({'user'})))
        result = dispatch(registry, self.db, user, run.id, self.conversation_id, 'call-2', 'test_read', {})
        self.assertTrue(result['ok'], result)
        audit = self.db.query(AgentToolExecution).filter_by(run_id=run.id).one()
        self.assertEqual(audit.execution_status, 'succeeded')

    def test_tool_completion_cannot_overwrite_timeout_in_mysql(self):
        user = self.db.get(User, self.user_id)
        user.roles.append(self.db.query(Role).filter_by(role_code='user').one()); self.db.flush()
        run, _ = begin_run(self.db, self.user_id, self.conversation_id, secrets.token_hex(16), 'test', 'test', 'v')
        run_id = run.id
        def already_timed_out(db, user, args):
            db.execute(update(AgentToolExecution).where(AgentToolExecution.run_id == run_id)
                       .values(execution_status='timed_out'))
            db.commit()
            return {'ok': True}
        registry = ToolRegistry()
        registry.register(Tool('test_read', 'read', EmptyInput, already_timed_out, frozenset({'user'})))
        result = dispatch(registry, self.db, user, run_id, self.conversation_id, 'call-timeout', 'test_read', {})
        self.assertEqual(result['error']['code'], 'TOOL_TIMEOUT')
        self.db.expire_all()
        self.assertEqual(self.db.query(AgentToolExecution).filter_by(run_id=run_id).one().execution_status, 'timed_out')

    @patch('app.api.admin_agent.fetch_metrics', return_value={'status': 'unavailable', 'tokens': None, 'cost': None, 'updated_at': None})
    def test_monitoring_aggregates_mysql_without_user_content(self, external):
        result = metrics(days=7, admin=self.db.get(User, self.user_id), db=self.db)
        self.assertIn('runs', result)
        self.assertIn('tool_calls', result)
        self.assertIsNone(result['tokens'])
