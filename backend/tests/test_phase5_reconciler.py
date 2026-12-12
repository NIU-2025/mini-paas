import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from app.services.instance_reconciler import reconcile_one


class ReconcilerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, 0, 10)
        self.db, self.core, self.apps = MagicMock(), MagicMock(), MagicMock()
        self.user = Obj(id=1, namespace_name='alice')
        self.instance = Obj(id=5, user_id=1, creation_status='provisioning', desired_state='running',
            operation_status='idle', cleanup_action=None, provisioning_started_at=self.now - timedelta(seconds=10),
            operation_started_at=None, operation_error_code=None, failure_code=None, deployment_name='mp-5', pvc_name='mp-5-workspace')
        self.lock_quota = patch('app.services.instance_reconciler.lock_user_quota').start()
        self.release = patch('app.services.instance_reconciler.release_instance_resources').start()
        self.addCleanup(patch.stopall)

    @patch('app.services.instance_reconciler.verify_ownership')
    @patch('app.services.instance_reconciler.read_optional', return_value=Obj())
    @patch('app.services.instance_reconciler.instance_pods')
    def test_ready_finishes_creation(self, pods, pvc, verify):
        pods.return_value = [Obj(status=Obj(conditions=[Obj(type='Ready', status='True')]))]
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(self.instance.creation_status, 'created')

    @patch('app.services.instance_reconciler.instance_pods')
    def test_timeout_schedules_cleanup_not_immediate_deletion(self, pods):
        pods.return_value = []
        self.instance.provisioning_started_at = self.now - timedelta(seconds=601)
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(self.instance.creation_status, 'failed')
        self.assertEqual(self.instance.operation_status, 'cleanup_pending')
        self.assertEqual(self.instance.cleanup_action, 'creation_failure')

    @patch('app.services.instance_reconciler.cleanup_instance', return_value=True)
    def test_user_delete_removes_record_only_after_cleanup(self, cleanup):
        self.instance.creation_status = 'created'
        self.instance.operation_status = 'deleting'
        self.instance.cleanup_action = 'user_delete'
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.db.delete.assert_called_once_with(self.instance)
        self.release.assert_called_once()

    @patch('app.services.instance_reconciler.cleanup_instance')
    def test_created_instance_runtime_crash_does_not_cleanup_pvc(self, cleanup):
        self.instance.creation_status = 'created'
        self.instance.operation_status = 'idle'
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        cleanup.assert_not_called()

    @patch('app.services.instance_reconciler.cleanup_instance')
    def test_invalid_creation_failure_state_never_deletes_created_instance(self, cleanup):
        self.instance.creation_status = 'created'
        self.instance.operation_status = 'cleanup_pending'
        self.instance.cleanup_action = 'creation_failure'
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        cleanup.assert_not_called()
        self.assertEqual(self.instance.operation_error_code, 'invalid_cleanup_state')

    @patch('app.services.instance_reconciler.cleanup_instance', side_effect=RuntimeError('offline'))
    def test_cleanup_failure_keeps_record_for_retry(self, cleanup):
        self.instance.creation_status = 'failed'
        self.instance.operation_status = 'cleanup_pending'
        self.instance.cleanup_action = 'creation_failure'
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.db.delete.assert_not_called()
        self.assertEqual(self.instance.operation_status, 'cleanup_pending')

    @patch('app.services.instance_reconciler.cleanup_instance', return_value=True)
    def test_release_error_keeps_instance_for_retry(self, cleanup):
        from app.services.resource_quota_service import QuotaError
        self.instance.creation_status = 'created'
        self.instance.operation_status = 'deleting'
        self.instance.cleanup_action = 'user_delete'
        self.release.side_effect = QuotaError('resource_allocation_inconsistent', 'inconsistent')
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.db.delete.assert_not_called()
        self.assertEqual(self.instance.operation_status, 'cleanup_pending')
        self.assertEqual(self.instance.operation_error_code, 'resource_allocation_inconsistent')
        self.db.begin_nested.return_value.__exit__.assert_called_once()

    @patch('app.services.instance_reconciler.cleanup_instance', side_effect=[False, True])
    def test_creation_cleanup_can_resume_later(self, cleanup):
        self.instance.creation_status = 'failed'
        self.instance.operation_status = 'cleanup_pending'
        self.instance.cleanup_action = 'creation_failure'
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(self.instance.operation_status, 'cleanup_pending')
        self.release.assert_not_called()
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(self.instance.operation_status, 'idle')
        self.assertIsNone(self.instance.cleanup_action)

    @patch('app.services.instance_reconciler._deployment')
    @patch('app.services.instance_reconciler.instance_pods')
    def test_restart_waits_for_new_ready_pod_with_rollout_marker(self, pods, deployment):
        self.instance.creation_status = 'created'
        self.instance.operation_status = 'restarting'
        self.instance.operation_started_at = self.now - timedelta(seconds=10)
        stamp = self.instance.operation_started_at.isoformat() + '+00:00'
        deployment.return_value = Obj(spec=Obj(template=Obj(metadata=Obj(annotations={'mini-paas.io/restarted-at': stamp}))))
        old = Obj(status=Obj(conditions=[Obj(type='Ready', status='True')]),
                  metadata=Obj(creation_timestamp=self.now, annotations={}))
        pods.return_value = [old]
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(self.instance.operation_status, 'restarting')
        old.metadata.annotations = {'mini-paas.io/restarted-at': stamp}
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(self.instance.operation_status, 'idle')

    @patch('app.services.instance_reconciler._deployment')
    @patch('app.services.instance_reconciler.instance_pods', return_value=[])
    def test_timed_out_audited_start_remains_unknown_until_reconciled(self, pods, deployment):
        self.instance.creation_status = 'created'
        self.instance.desired_state = 'running'
        self.instance.operation_status = 'starting'
        self.instance.operation_started_at = self.now - timedelta(seconds=601)
        self.instance.active_operation_id = 'op-1'
        deployment.return_value = Obj(spec=Obj(replicas=1))
        audit = Obj(execution_status='accepted', error_code=None)
        self.db.scalars.return_value.first.return_value = audit
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(audit.execution_status, 'unknown')
        self.assertEqual(audit.error_code, 'operation_timeout')
        self.assertEqual(self.instance.operation_status, 'starting')
        self.assertEqual(self.instance.active_operation_id, 'op-1')
        pods.return_value = [Obj(status=Obj(conditions=[Obj(type='Ready', status='True')]))]
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(audit.execution_status, 'succeeded')
        self.assertIsNone(audit.error_code)
        self.assertIsNone(self.instance.active_operation_id)
        self.assertTrue(self.db.execute.called)

    @patch('app.services.instance_reconciler.cleanup_instance', return_value=True)
    def test_cleanup_releases_the_already_failed_audit_binding(self, cleanup):
        self.instance.creation_status = 'failed'
        self.instance.operation_status = 'cleanup_pending'
        self.instance.cleanup_action = 'creation_failure'
        self.instance.failure_code = 'quota_exceeded'
        self.instance.active_operation_id = 'op-1'
        audit = Obj(execution_status='failed', error_code='quota_exceeded', finished_at=self.now)
        self.db.scalars.return_value.first.return_value = audit
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(audit.execution_status, 'failed')
        self.assertEqual(audit.error_code, 'quota_exceeded')
        self.assertIsNone(self.instance.active_operation_id)
        self.assertEqual(self.instance.operation_status, 'idle')
        self.release.assert_called_once()

    @patch('app.services.instance_reconciler.instance_pods', return_value=[])
    def test_creation_timeout_retains_failed_audit_until_cleanup(self, pods):
        self.instance.provisioning_started_at = self.now - timedelta(seconds=601)
        self.instance.active_operation_id = 'op-1'
        audit = Obj(execution_status='accepted', error_code=None, finished_at=None)
        self.db.scalars.return_value.first.return_value = audit
        reconcile_one(self.db, self.user, self.instance, self.core, self.apps, self.now)
        self.assertEqual(audit.execution_status, 'failed')
        self.assertEqual(audit.error_code, 'provisioning_timeout')
        self.assertEqual(self.instance.operation_status, 'cleanup_pending')
        self.assertEqual(self.instance.active_operation_id, 'op-1')


class ReconcilerLockOrderTests(unittest.TestCase):
    def _run(self, selected_status, current_status):
        from app.services.instance_reconciler import reconcile_instances
        scan, worker = MagicMock(), MagicMock()
        scan.execute.return_value.all.return_value = [(5, 1, selected_status)]
        instance = Obj(id=5, user_id=1, operation_status=current_status)
        quota = Obj(user_id=1)
        if selected_status in ('deleting', 'cleanup_pending'):
            worker.scalars.side_effect = [Obj(first=lambda: quota), Obj(first=lambda: instance)]
        else:
            worker.scalars.return_value.first.return_value = instance
        worker.get.return_value = Obj(id=1)
        worker.deleted = []
        sessions = MagicMock()
        sessions.side_effect = [MagicMock(__enter__=MagicMock(return_value=scan), __exit__=MagicMock(return_value=False)),
                                MagicMock(__enter__=MagicMock(return_value=worker), __exit__=MagicMock(return_value=False))]
        with patch('app.services.instance_reconciler.SessionLocal', sessions), \
             patch('app.services.instance_reconciler.make_instance_clients', return_value=(MagicMock(), MagicMock())), \
             patch('app.services.instance_reconciler.reconcile_resource_quotas'), \
             patch('app.services.instance_reconciler.audit_resource_quotas'), \
             patch('app.services.instance_reconciler.reconcile_one') as reconcile:
            reconcile_instances()
        return worker, reconcile

    def test_regular_reconciliation_does_not_lock_quota(self):
        worker, reconcile = self._run('starting', 'starting')
        self.assertEqual(worker.scalars.call_count, 1)
        self.assertIn('FROM instances', str(worker.scalars.call_args_list[0].args[0]))
        reconcile.assert_called_once()

    def test_cleanup_locks_quota_before_instance(self):
        worker, reconcile = self._run('cleanup_pending', 'cleanup_pending')
        self.assertEqual(worker.scalars.call_count, 2)
        self.assertIn('user_resource_quotas', str(worker.scalars.call_args_list[0].args[0]))
        self.assertIn('FROM instances', str(worker.scalars.call_args_list[1].args[0]))
        reconcile.assert_called_once()

    def test_racing_cleanup_releases_instance_without_locking_quota(self):
        worker, reconcile = self._run('starting', 'deleting')
        self.assertEqual(worker.scalars.call_count, 1)
        worker.rollback.assert_called_once()
        reconcile.assert_not_called()
