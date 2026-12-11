import unittest
from pathlib import Path
from app.db.base import Base
import app.models


class AgentModelTests(unittest.TestCase):
    def test_agent_tables_and_identity_constraints_are_registered(self):
        tables = Base.metadata.tables
        expected = {'agent_conversations', 'agent_messages', 'agent_memories', 'agent_runs', 'agent_tool_executions'}
        self.assertTrue(expected <= set(tables))
        self.assertEqual(str(tables['agent_conversations'].c.user_id.type), str(tables['users'].c.id.type))
        self.assertTrue({'active_run_id', 'summary_until_sequence_no'} <= set(tables['agent_conversations'].c.keys()))
        self.assertTrue({'request_id', 'heartbeat_at', 'cancel_requested_at'} <= set(tables['agent_runs'].c.keys()))
        self.assertTrue({'authorization_status', 'execution_status', 'arguments'} <= set(tables['agent_tool_executions'].c.keys()))

    def test_migration_uses_mysql_expression_defaults_and_table_options(self):
        migration = (Path(__file__).parents[1] / 'alembic/versions/20261211_06_agent.py').read_text(encoding='utf-8')
        self.assertNotIn("sa.text('utc_timestamp()')", migration)
        self.assertEqual(migration.count("mysql_charset='utf8mb4'"), 5)
