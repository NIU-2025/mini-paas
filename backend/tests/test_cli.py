import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from app.cli import main


class CliTests(unittest.TestCase):
    @patch('app.cli.provision_user_namespace')
    @patch('app.cli.SessionLocal')
    def test_provisions_existing_user(self, factory, provision):
        db = MagicMock()
        factory.return_value.__enter__.return_value = db
        db.scalars.return_value.first.return_value = SimpleNamespace(username='alice', namespace_name='alice')
        provision.return_value = True
        self.assertEqual(main(['provision-namespace', '--username', 'alice']), 0)

    @patch('app.cli.SessionLocal')
    def test_missing_user_returns_failure(self, factory):
        factory.return_value.__enter__.return_value.scalars.return_value.first.return_value = None
        self.assertEqual(main(['provision-namespace', '--username', 'missing']), 1)
