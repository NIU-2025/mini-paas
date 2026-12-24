import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app
from app.api.admin_agent import runs
from app.api.agent import _conversation_owned, _prepare_run
from app.agent.runs import RunConflict
from app.services.personal_model_config import ModelConfigError


class AgentApiTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.user = SimpleNamespace(id=1, roles=[SimpleNamespace(role_code='user')])
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def test_create_conversation_uses_authenticated_user(self):
        result = self.client.post('/agent/conversations', json={'title': 'test'})
        self.assertEqual(result.status_code, 201)
        self.assertEqual(self.db.add.call_args.args[0].user_id, 1)

    def test_other_user_conversation_is_not_readable(self):
        self.db.scalars.return_value.first.return_value = None
        response = self.client.get('/agent/conversations/other/messages')
        self.assertEqual(response.status_code, 404)
        self.assertIn('agent_conversations.user_id', str(self.db.scalars.call_args.args[0]))

    def test_identity_fields_cannot_be_supplied(self):
        response = self.client.post('/agent/conversations', json={'title': 'test', 'user_id': 2})
        self.assertEqual(response.status_code, 422)

    def test_operation_audits_are_scoped_to_authenticated_user(self):
        self.db.scalars.return_value.all.return_value = []
        response = self.client.get('/agent/operation-audits')
        self.assertEqual(response.status_code, 200)
        statement = self.db.scalars.call_args.args[0]
        self.assertIn('operation_audits.actor_user_id', str(statement))
        self.assertIn(1, statement.compile().params.values())

    def test_other_users_operation_is_not_found(self):
        self.db.scalars.return_value.first.return_value = None
        response = self.client.get('/agent/operations/other')
        self.assertEqual(response.status_code, 404)
        self.assertIn('operation_audits.actor_user_id', str(self.db.scalars.call_args.args[0]))

    def test_cancel_other_users_run_is_not_found(self):
        self.db.scalars.return_value.first.return_value = None
        response = self.client.post('/agent/runs/other-run/cancel')
        self.assertEqual(response.status_code, 404)
        self.assertIn('agent_runs.user_id', str(self.db.scalars.call_args.args[0]))

    def test_memory_delete_is_scoped_to_logged_in_user(self):
        self.db.scalars.return_value.first.return_value = None
        response = self.client.delete('/agent/memories/9')
        self.assertEqual(response.status_code, 404)
        self.assertIn('agent_memories.user_id', str(self.db.scalars.call_args.args[0]))

    @patch('app.agent.prompts.manager.load_prompt', return_value=('prompt', 'v1'))
    @patch('app.api.agent._prepare_run', side_effect=ModelConfigError('请先配置个人大语言模型'))
    @patch('app.api.agent._conversation_owned', return_value=True)
    @patch('app.core.config.settings.llm_api_key', 'system-key-must-not-be-used')
    def test_chat_reports_missing_model_configuration(self, owned, prepare, prompt):
        response = self.client.post('/agent/conversations/conversation-1/chat',
                                    json={'request_id': '4a62b08b-a413-4264-b78c-a53f9e756a31', 'message': 'hello'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('个人大语言模型', response.json()['detail'])
        owned.assert_called_once_with(1, 'conversation-1')

    @patch('app.api.agent.SessionLocal')
    def test_conversation_check_uses_owned_session(self, session_factory):
        db = session_factory.return_value.__enter__.return_value
        db.scalars.return_value.first.return_value = 'conversation-1'
        self.assertTrue(_conversation_owned(1, 'conversation-1'))
        self.assertIn('agent_conversations.user_id', str(db.scalars.call_args.args[0]))
        session_factory.return_value.__exit__.assert_called_once()

    @patch('app.api.agent.begin_run')
    @patch('app.api.agent.SessionLocal')
    def test_prepare_run_closes_session_and_returns_scalars(self, session_factory, begin):
        db = session_factory.return_value.__enter__.return_value
        begin.return_value = (SimpleNamespace(id='run', status='running'), True)
        self.assertEqual(_prepare_run(1, 'conversation', 'request', 'hello', 'v1'), ('run', 'running', True))
        self.assertIs(begin.call_args.args[0], db)
        session_factory.return_value.__exit__.assert_called_once()

    @patch('app.api.agent.begin_run', side_effect=RuntimeError('failed'))
    @patch('app.api.agent.SessionLocal')
    def test_prepare_run_rolls_back_and_closes_session_on_error(self, session_factory, begin):
        db = session_factory.return_value.__enter__.return_value
        with self.assertRaises(RuntimeError):
            _prepare_run(1, 'conversation', 'request', 'hello', 'v1')
        db.rollback.assert_called_once()
        session_factory.return_value.__exit__.assert_called_once()

    @patch('app.api.agent._conversation_owned', return_value=False)
    def test_chat_rejects_conversation_not_owned(self, owned):
        response = self.client.post('/agent/conversations/other/chat',
                                    json={'request_id': '4a62b08b-a413-4264-b78c-a53f9e756a31', 'message': 'hello'})
        self.assertEqual(response.status_code, 404)
        owned.assert_called_once_with(1, 'other')

    @patch('app.agent.prompts.manager.load_prompt', return_value=('prompt', 'v1'))
    @patch('app.api.agent._prepare_run', return_value=('run-1', 'running', False))
    @patch('app.api.agent._conversation_owned', return_value=True)
    @patch('app.core.config.settings.llm_model', 'model')
    @patch('app.core.config.settings.llm_api_key', 'key')
    def test_duplicate_request_returns_existing_run(self, owned, prepare, prompt):
        request_id = '4a62b08b-a413-4264-b78c-a53f9e756a31'
        response = self.client.post('/agent/conversations/conversation-1/chat', json={'request_id': request_id, 'message': 'hello'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'run_id': 'run-1', 'status': 'running'})
        prepare.assert_called_once_with(1, 'conversation-1', request_id, 'hello', 'v1')

    @patch('app.agent.prompts.manager.load_prompt', return_value=('prompt', 'v1'))
    @patch('app.api.agent._prepare_run', side_effect=RunConflict())
    @patch('app.api.agent._conversation_owned', return_value=True)
    @patch('app.core.config.settings.llm_model', 'model')
    @patch('app.core.config.settings.llm_api_key', 'key')
    def test_chat_conflict_returns_409(self, owned, prepare, prompt):
        response = self.client.post('/agent/conversations/conversation-1/chat',
                                    json={'request_id': '4a62b08b-a413-4264-b78c-a53f9e756a31', 'message': 'hello'})
        self.assertEqual(response.status_code, 409)

    def test_admin_monitoring_rejects_normal_user(self):
        response = self.client.get('/admin/agent/metrics')
        self.assertEqual(response.status_code, 403)

    @patch('app.agent.monitoring.trace_summary', return_value={'cost_available': False})
    def test_run_list_includes_username_and_retains_identifiers_and_order(self, summary):
        run = SimpleNamespace(id='run-id', user_id=1, conversation_id='conversation', status='succeeded',
            model_name='model', prompt_version='version', trace_id='trace-id', error_code=None,
            duration_ms=1000, created_at=None, token_usage=None)
        self.db.execute.return_value.all.return_value = [(run, 'alice')]
        result = runs(page=2, page_size=10, admin=self.user, db=self.db)
        self.assertEqual(result['items'][0]['username'], 'alice')
        self.assertEqual(result['items'][0]['id'], 'run-id')
        self.assertEqual(result['items'][0]['trace_id'], 'trace-id')
        statement = str(self.db.execute.call_args.args[0])
        self.assertIn('agent_runs.created_at DESC', statement)
        self.assertIn('users', statement)

    @patch('app.agent.monitoring.fetch_trace')
    def test_trace_endpoint_uses_run_duration_when_langfuse_unavailable(self, fetch):
        self.user.roles[0].role_code = 'admin'
        self.db.get.return_value = SimpleNamespace(trace_id='trace-id', duration_ms=4597)
        fetch.return_value = {'status': 'unavailable', 'items': [], 'cursor': None, 'updated_at': None}
        response = self.client.get('/admin/agent/runs/run-id/trace')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['summary']['duration_seconds'], 4.597)
        self.assertFalse(response.json()['summary']['cost_available'])
