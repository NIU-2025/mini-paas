import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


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

    @patch('app.core.config.settings.llm_api_key', '')
    def test_chat_reports_missing_model_configuration(self):
        response = self.client.post('/agent/conversations/conversation-1/chat',
                                    json={'request_id': '4a62b08b-a413-4264-b78c-a53f9e756a31', 'message': 'hello'})
        self.assertEqual(response.status_code, 503)

    def test_admin_monitoring_rejects_normal_user(self):
        response = self.client.get('/admin/agent/metrics')
        self.assertEqual(response.status_code, 403)
