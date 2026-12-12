import unittest
from unittest.mock import patch

from psycopg.conninfo import conninfo_to_dict
from app.agent.checkpoints import checkpoint_conninfo
from app.cli import main


class CheckpointTests(unittest.TestCase):
    @patch('app.agent.checkpoints.settings.checkpoint_db_password', "special ' \\ password")
    def test_password_is_encoded_as_one_parameter(self):
        self.assertEqual(conninfo_to_dict(checkpoint_conninfo())['password'], "special ' \\ password")

    @patch('app.agent.checkpoints.settings.checkpoint_db_password', '')
    def test_missing_password_fails_closed(self):
        with self.assertRaises(ValueError):
            checkpoint_conninfo()

    @patch('app.agent.checkpoints.migrate_checkpoints')
    def test_cli_failure_returns_nonzero(self, migrate):
        async def fail():
            raise RuntimeError('private connection details')
        migrate.side_effect = fail
        self.assertEqual(main(['migrate-checkpoints']), 1)
