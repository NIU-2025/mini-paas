import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


class Phase4ApiTests(unittest.TestCase):
    def setUp(self):
        self.user = Obj(id=1, username='alice', namespace_name='alice', namespace_status='ready', roles=[Obj(role_code='user')])
        self.db = MagicMock()
        self.quota = Obj(user_id=1, cpu_quota_millicores=2000, memory_quota_mib=2048, storage_quota_gib=20,
            cpu_allocated_millicores=0, memory_allocated_mib=0, storage_allocated_gib=0,
            k8s_sync_status='synced', quota_version=1, k8s_synced_version=1, k8s_sync_error_code=None)
        self.db.scalars.return_value.first.return_value = self.quota
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: self.db
        self.client = TestClient(app)
        self.addCleanup(app.dependency_overrides.clear)

    def test_admin_image_api_forbidden_to_user(self):
        self.assertEqual(self.client.get('/admin/images').status_code, 403)

    def test_public_images_query_filters_disabled(self):
        self.db.scalars.return_value.all.return_value = []
        self.assertEqual(self.client.get('/images').status_code, 200)
        statement = str(self.db.scalars.call_args.args[0])
        self.assertIn('container_images.is_active IS true', statement)

    def test_admin_can_create_and_edit_image(self):
        self.user.roles = [Obj(role_code='admin')]
        def capture_new(image):
            image.id = 7
            image.created_at = None
            image.updated_at = None
        self.db.add.side_effect = capture_new
        response = self.client.post('/admin/images', json={'display_name': 'Python', 'image_ref': 'python:3.11-slim'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['image_ref'], 'python:3.11-slim')
        image = self.db.add.call_args.args[0]
        self.db.get.return_value = image
        response = self.client.patch('/admin/images/7', json={'is_active': False})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['is_active'])

    def test_creation_rejects_other_namespace(self):
        body = {'name': 'dev', 'image_id': 1, 'cpu_millicores': 500, 'memory_mib': 512, 'storage_gib': 5}
        for key in ('namespace', 'namespace_name', 'owner_user_id'):
            response = self.client.post('/instances', json={**body, key: 'bob'})
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get('/instances?namespace=bob').status_code, 422)

    def test_not_ready_and_unavailable_image_rejected(self):
        body = {'name': 'dev', 'image_id': 1, 'cpu_millicores': 500, 'memory_mib': 512, 'storage_gib': 5}
        self.user.namespace_status = 'pending'
        self.assertEqual(self.client.post('/instances', json=body).status_code, 409)
        self.user.namespace_status = 'ready'
        self.db.get.return_value = Obj(is_active=False)
        with patch('app.api.instances._quota_preflight', return_value=(self.user, self.quota, MagicMock(), MagicMock())):
            self.assertEqual(self.client.post('/instances', json=body).status_code, 404)

    def test_reserved_or_mismatched_workspace_is_rejected(self):
        body = {'name': 'dev', 'image_id': 1, 'cpu_millicores': 500, 'memory_mib': 512, 'storage_gib': 5}
        self.user.namespace_name = 'niu-service'
        self.assertEqual(self.client.post('/instances', json=body).status_code, 409)
        self.user.namespace_name = 'bob'
        self.assertEqual(self.client.post('/instances', json=body).status_code, 409)

    def test_other_users_instance_is_not_found(self):
        self.db.scalars.return_value.first.return_value = None
        self.assertEqual(self.client.get('/instances/99').status_code, 404)

    @patch('app.api.instances.make_instance_clients')
    def test_missing_protection_blocks_creation(self, clients):
        from kubernetes.client.exceptions import ApiException
        core, apps = MagicMock(), MagicMock()
        core.read_namespaced_resource_quota.side_effect = ApiException(status=404)
        clients.return_value = core, apps
        self.db.get.return_value = Obj(id=1, is_active=True)
        self.db.scalar.return_value = None
        response = self.client.post('/instances', json={'name': 'dev', 'image_id': 1,
            'cpu_millicores': 500, 'memory_mib': 512, 'storage_gib': 5})
        self.assertEqual(response.status_code, 409)
        self.db.add.assert_not_called()

    @patch('app.api.instances.make_instance_clients')
    def test_custom_in_range_spec_reaches_resource_protection(self, clients):
        from kubernetes.client.exceptions import ApiException
        core, apps = MagicMock(), MagicMock()
        core.read_namespaced_resource_quota.side_effect = ApiException(status=404)
        clients.return_value = core, apps
        self.db.get.return_value = Obj(id=1, is_active=True)
        self.db.scalar.return_value = None
        response = self.client.post('/instances', json={'name': 'dev', 'image_id': 1,
            'cpu_millicores': 750, 'memory_mib': 768, 'storage_gib': 3})
        self.assertEqual(response.status_code, 409)
        core.read_namespaced_resource_quota.assert_called_once()
