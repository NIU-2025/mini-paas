import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


class RegistryApiTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=1, roles=[SimpleNamespace(role_code='admin')])
        self.db = MagicMock()
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def test_import_rejects_outside_prefix_and_keeps_valid_item(self):
        self.db.scalar.return_value = None
        response = self.client.post('/admin/registry/images/import', json={'items': [
            {'repository': 'mini-paas/mini-paas-backend', 'tag': 'v1', 'display_name': 'backend'},
            {'repository': 'mini-paas/workloads/python-ssh', 'tag': '3.11.15', 'display_name': 'Python', 'ssh_supported': True},
        ]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r['status'] for r in response.json()['results']], ['invalid', 'imported'])
        image = self.db.add.call_args.args[0]
        self.assertEqual(image.image_ref, 'DESKTOP-12UBIUV:5000/mini-paas/workloads/python-ssh:3.11.15')
        self.assertTrue(image.ssh_supported)

    def test_non_admin_cannot_import(self):
        self.user.roles = [SimpleNamespace(role_code='user')]
        response = self.client.post('/admin/registry/images/import', json={'items': []})
        self.assertEqual(response.status_code, 403)
