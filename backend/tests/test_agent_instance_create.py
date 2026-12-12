import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.agent.runs import utcnow
from app.schemas.instance import InstanceCreate
from app.services.instance_application_service import create_instance_intent, provision_created_instance
from app.services.operation_service import payload_hash, OperationConflict


class AgentCreateTransactionTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.scalars.return_value.all.return_value = []
        self.db.scalar.return_value = None
        self.user = SimpleNamespace(id=1, username='alice', namespace_name='alice')
        self.body = InstanceCreate(name='demo', image_id=4, cpu_millicores=500,
                                   memory_mib=512, storage_gib=5, ssh_enabled=False)
        self.image = SimpleNamespace(id=4, image_ref='registry/workloads/ubuntu:1', ssh_supported=True,
            image_pull_policy='IfNotPresent', startup_command=None, startup_args=None)
        self.quota = SimpleNamespace(user_id=1, cpu_allocated_millicores=0, memory_allocated_mib=0,
            storage_allocated_gib=0, cpu_quota_millicores=2000, memory_quota_mib=2048, storage_quota_gib=20,
            k8s_sync_status='synced', quota_version=1, k8s_synced_version=1)
        payload = {'arguments': self.body.model_dump(), 'namespace': 'alice'}
        self.operation = SimpleNamespace(operation_id='op', approval_status='approved', approved_by_user_id=1,
            actor_user_id=1, target_user_id=1, action_type='create', intent_committed_at=None,
            execution_status='pending', expires_at=utcnow() + timedelta(minutes=1), request_payload=payload,
            payload_hash=payload_hash(payload), namespace_snapshot='alice')
        def add(obj):
            if hasattr(obj, 'deployment_name'):
                obj.id = 17
        self.db.add.side_effect = add

    def test_approval_reservation_and_intent_are_committed_together(self):
        instance_id, image_snapshot = create_instance_intent(self.db, self.user, self.body,
                                                              self.quota, self.image, self.operation)
        self.assertEqual(instance_id, 17)
        self.assertEqual(self.quota.cpu_allocated_millicores, 500)
        self.assertEqual(self.operation.resource_id, 17)
        self.assertEqual(self.operation.execution_status, 'accepted')
        self.assertIsNotNone(self.operation.intent_committed_at)
        self.assertEqual(image_snapshot.image_pull_policy, 'IfNotPresent')
        self.db.commit.assert_called_once()

    def test_tampered_approval_does_not_commit(self):
        self.operation.request_payload['arguments']['name'] = 'changed'
        with self.assertRaises(OperationConflict):
            create_instance_intent(self.db, self.user, self.body, self.quota, self.image, self.operation)
        self.db.commit.assert_not_called()

    def test_capacity_blocks_before_creating_any_instance(self):
        self.db.scalars.return_value.all.return_value = [1, 2, 3]
        with self.assertRaises(Exception) as error:
            create_instance_intent(self.db, self.user, self.body, self.quota, self.image, self.operation)
        self.assertEqual(error.exception.status_code, 409)
        self.db.add.assert_not_called()
        self.db.commit.assert_not_called()

    def test_uncertain_kubernetes_result_records_unknown_without_recreating(self):
        instance = SimpleNamespace(id=17, user_id=1, creation_status='provisioning',
            operation_status='idle', active_operation_id='op', failure_code=None)
        self.db.scalars.return_value.first.return_value = instance
        create = MagicMock(side_effect=TimeoutError())
        with self.assertRaises(Exception) as error:
            provision_created_instance(self.db, self.user, 17, SimpleNamespace(), None, None, create_fn=create)
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(instance.creation_status, 'provisioning')
        self.assertEqual(instance.active_operation_id, 'op')
        self.assertIn('operation_audits', str(self.db.execute.call_args.args[0]))
        create.assert_called_once()
        self.db.commit.assert_called_once()

    def test_explicit_creation_failure_records_failed_and_schedules_cleanup(self):
        from app.services.instance_service import CreationError
        instance = SimpleNamespace(id=17, user_id=1, creation_status='provisioning',
            operation_status='idle', active_operation_id='op', failure_code=None, cleanup_action=None)
        self.db.scalars.return_value.first.return_value = instance
        create = MagicMock(side_effect=CreationError('quota_exceeded', 409))
        with self.assertRaises(Exception) as error:
            provision_created_instance(self.db, self.user, 17, SimpleNamespace(), None, None, create_fn=create)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(instance.creation_status, 'failed')
        self.assertEqual(instance.operation_status, 'cleanup_pending')
        self.assertEqual(instance.active_operation_id, 'op')
        audit_update = self.db.execute.call_args_list[0].args[0]
        self.assertIn('failed', audit_update.compile().params.values())
        self.db.commit.assert_called_once()

    def test_current_authorization_uses_locked_fresh_role_query(self):
        from app.agent.operation_workflow import _current_authorized
        self.user.status = 'active'
        self.db.scalars.return_value.all.return_value = ['user']
        tool = SimpleNamespace(allowed_roles={'user', 'admin'})
        self.assertTrue(_current_authorized(self.db, self.user, tool))
        statement = str(self.db.scalars.call_args.args[0])
        self.assertIn('user_roles', statement)
        self.assertIn('FOR UPDATE', statement)
        self.db.scalars.return_value.all.return_value = []
        self.assertFalse(_current_authorized(self.db, self.user, tool))
        self.user.status = 'disabled'
        self.assertFalse(_current_authorized(self.db, self.user, tool))
