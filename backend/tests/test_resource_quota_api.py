import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from app.api.auth_dependencies import authenticated_user
from app.db.dependencies import get_db
from app.main import app


class ResourceQuotaApiTests(unittest.TestCase):
    def setUp(self):
        self.user = Obj(id=1, username='alice', roles=[Obj(role_code='user')])
        self.quota = Obj(user_id=1, cpu_quota_millicores=2000, memory_quota_mib=2048,
            storage_quota_gib=20, cpu_allocated_millicores=500, memory_allocated_mib=512,
            storage_allocated_gib=5, k8s_sync_status='synced', quota_version=1,
            k8s_synced_version=1, k8s_sync_error_code=None)
        self.db = MagicMock()
        self.db.get.return_value = self.user
        self.db.scalars.return_value.first.return_value = self.quota
        app.dependency_overrides[authenticated_user] = lambda: self.user
        app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def test_user_can_read_own_quota_but_cannot_access_admin_endpoint(self):
        response = self.client.get('/users/me/resource-quota')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['cpu']['available_millicores'], 1500)
        self.assertEqual(self.client.get('/admin/users/2/resource-quota').status_code, 403)
        self.assertEqual(self.client.patch('/admin/users/2/resource-quota', json={}).status_code, 403)

    def test_admin_update_enforces_allocations_and_marks_pending(self):
        self.user.roles = [Obj(role_code='admin')]
        body = {'cpu_quota_millicores': 499, 'memory_quota_mib': 2048, 'storage_quota_gib': 20}
        response = self.client.patch('/admin/users/1/resource-quota', json=body)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail']['code'], 'resource_quota_below_allocated')
        self.assertEqual(self.quota.cpu_quota_millicores, 2000)
        body['cpu_quota_millicores'] = 3000
        response = self.client.patch('/admin/users/1/resource-quota', json=body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['k8s_sync_status'], 'pending')
        self.assertEqual(response.json()['quota_version'], 2)
        self.assertEqual(response.json()['k8s_synced_version'], 1)

    def test_update_rejects_invalid_types_and_allocated_fields(self):
        self.user.roles = [Obj(role_code='admin')]
        body = {'cpu_quota_millicores': 2000, 'memory_quota_mib': 2048, 'storage_quota_gib': 20}
        for invalid in [0, -1, 1.5, True, '2000']:
            self.assertEqual(self.client.patch('/admin/users/1/resource-quota', json={**body, 'cpu_quota_millicores': invalid}).status_code, 422)
        self.assertEqual(self.client.patch('/admin/users/1/resource-quota', json={**body, 'cpu_allocated_millicores': 0}).status_code, 422)
