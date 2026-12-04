import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock
from kubernetes.client.exceptions import ApiException
from app.services.instance_lifecycle import cleanup_instance, OwnershipError, scale_instance, restart_instance


class LifecycleCleanupTests(unittest.TestCase):
    def setUp(self):
        self.user = Obj(id=7, namespace_name='alice')
        self.instance = Obj(id=12, user_id=7, deployment_name='mp-12', pvc_name='mp-12-workspace')
        self.core, self.apps = MagicMock(), MagicMock()
        labels = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas',
                  'mini-paas.io/user-id': '7', 'mini-paas.io/instance-id': '12'}
        self.apps.read_namespaced_deployment.return_value.metadata = Obj(labels=labels, uid='dep-uid', deletion_timestamp=None)
        self.apps.read_namespaced_deployment.return_value.metadata.resource_version = '42'
        self.core.read_namespaced_persistent_volume_claim.return_value.metadata = Obj(labels=labels, uid='pvc-uid', deletion_timestamp=None)
        self.core.list_namespaced_pod.return_value.items = []

    def test_delete_deployment_first_and_wait_before_pvc(self):
        self.assertFalse(cleanup_instance(self.user, self.instance, self.core, self.apps))
        self.apps.delete_namespaced_deployment.assert_called_once()
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()
        self.assertEqual(self.apps.delete_namespaced_deployment.call_args.kwargs['body'].preconditions.uid, 'dep-uid')

    def test_conflicting_owner_is_never_deleted(self):
        self.apps.read_namespaced_deployment.return_value.metadata.labels['mini-paas.io/user-id'] = '8'
        with self.assertRaises(OwnershipError):
            cleanup_instance(self.user, self.instance, self.core, self.apps)
        self.apps.delete_namespaced_deployment.assert_not_called()
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()

    def test_missing_resources_are_idempotent(self):
        self.apps.read_namespaced_deployment.side_effect = ApiException(status=404)
        self.core.read_namespaced_persistent_volume_claim.side_effect = ApiException(status=404)
        self.assertTrue(cleanup_instance(self.user, self.instance, self.core, self.apps))

    def test_waits_for_pods_before_deleting_pvc(self):
        self.apps.read_namespaced_deployment.side_effect = ApiException(status=404)
        self.core.list_namespaced_pod.return_value.items = [Obj()]
        self.assertFalse(cleanup_instance(self.user, self.instance, self.core, self.apps))
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()

    def test_pvc_delete_uses_uid_precondition(self):
        self.apps.read_namespaced_deployment.side_effect = ApiException(status=404)
        self.assertFalse(cleanup_instance(self.user, self.instance, self.core, self.apps))
        self.assertEqual(self.core.delete_namespaced_persistent_volume_claim.call_args.kwargs['body'].preconditions.uid, 'pvc-uid')

    def test_foreign_pvc_is_never_deleted(self):
        self.apps.read_namespaced_deployment.side_effect = ApiException(status=404)
        self.core.read_namespaced_persistent_volume_claim.return_value.metadata.labels['mini-paas.io/instance-id'] = '99'
        with self.assertRaises(OwnershipError):
            cleanup_instance(self.user, self.instance, self.core, self.apps)
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()

    def test_scale_changes_only_replicas(self):
        scale_instance(self.user, self.instance, self.apps, 0)
        body = self.apps.patch_namespaced_deployment.call_args.args[2]
        self.assertEqual(body['spec']['replicas'], 0)
        self.assertEqual(body['metadata']['resourceVersion'], '42')
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()

    def test_restart_changes_pod_template_annotation(self):
        restart_instance(self.user, self.instance, self.apps, '2026-12-04T00:00:00Z')
        body = self.apps.patch_namespaced_deployment.call_args.args[2]
        self.assertEqual(body['spec']['template']['metadata']['annotations']['mini-paas.io/restarted-at'], '2026-12-04T00:00:00Z')
