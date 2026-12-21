import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from kubernetes.client.exceptions import ApiException
from app.services.instance_service import create_resources, instance_runtime, ensure_protection, CreationError
from app.core.config import settings


class InstanceServiceTests(unittest.TestCase):
    def setUp(self):
        self.user = Obj(id=7, namespace_name='alice')
        self.instance = Obj(id=12, user_id=7, deployment_name='mp-12', pvc_name='mp-12-workspace',
            image_ref='python:3.11-slim', cpu_millicores=500, memory_mib=512, storage_gib=5)
        self.image = Obj(image_pull_policy='IfNotPresent', startup_command=['/bin/sh', '-c'], startup_args=['sleep 100'])
        self.core, self.apps = MagicMock(), MagicMock()
        self.quota = Obj(user_id=7, cpu_quota_millicores=2000, memory_quota_mib=2048, storage_quota_gib=20,
                         k8s_sync_status='synced', quota_version=1, k8s_synced_version=1)
        self.core.create_namespaced_persistent_volume_claim.return_value.metadata.uid = 'pvc-uid'

    @patch('app.services.instance_service.make_instance_clients')
    def test_resources_bind_to_user_and_do_not_create_pods(self, clients):
        clients.return_value = self.core, self.apps
        create_resources(self.user, self.instance, self.image)
        pvc = self.core.create_namespaced_persistent_volume_claim.call_args.args[1]
        deployment = self.apps.create_namespaced_deployment.call_args.args[1]
        self.assertEqual(pvc.metadata.namespace, 'alice')
        self.assertEqual(deployment.metadata.namespace, 'alice')
        container = deployment.spec.template.spec.containers[0]
        self.assertEqual(container.image_pull_policy, self.image.image_pull_policy)
        self.assertEqual(container.resources.requests, container.resources.limits)
        self.assertFalse(deployment.spec.template.spec.automount_service_account_token)
        self.core.create_namespaced_pod.assert_not_called()

    @patch('app.services.instance_service.make_instance_clients')
    def test_deployment_failure_cleans_only_new_pvc(self, clients):
        clients.return_value = self.core, self.apps
        self.apps.create_namespaced_deployment.side_effect = ApiException(status=403, reason='secret')
        with self.assertRaises(CreationError):
            create_resources(self.user, self.instance, self.image)
        self.core.delete_namespaced_persistent_volume_claim.assert_called_once()
        self.assertEqual(self.core.delete_namespaced_persistent_volume_claim.call_args.args[:2], ('mp-12-workspace', 'alice'))

    @patch('app.services.instance_service.make_instance_clients')
    def test_ambiguous_deployment_timeout_preserves_pvc(self, clients):
        clients.return_value = self.core, self.apps
        self.apps.create_namespaced_deployment.side_effect = TimeoutError('connection lost')
        with self.assertRaises(CreationError):
            create_resources(self.user, self.instance, self.image)
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()

    @patch('app.services.instance_service.make_instance_clients')
    def test_pvc_creation_failure_does_not_delete_existing_resources(self, clients):
        clients.return_value = self.core, self.apps
        self.core.create_namespaced_persistent_volume_claim.side_effect = ApiException(status=409)
        with self.assertRaises(CreationError):
            create_resources(self.user, self.instance, self.image)
        self.core.delete_namespaced_persistent_volume_claim.assert_not_called()
        self.apps.create_namespaced_deployment.assert_not_called()

    def test_image_pull_waiting_state_is_preserved(self):
        container_status = Obj(ready=False, restart_count=2, state=Obj(waiting=Obj(reason='ImagePullBackOff'), terminated=None))
        pod = Obj(metadata=Obj(name='pod', labels={'mini-paas.io/instance-id': '12', 'mini-paas.io/user-id': '7', 'mini-paas.io/managed-by': 'mini-paas'}),
                  status=Obj(phase='Pending', container_statuses=[container_status]), spec=Obj(node_name=None))
        result = instance_runtime(self.instance, [pod])
        self.assertEqual(result['pod_phase'], 'Pending')
        self.assertEqual(result['container_waiting_reason'], 'ImagePullBackOff')

    def test_empty_quota_is_not_protection(self):
        self.core.read_namespaced_resource_quota.return_value = Obj(spec=Obj(hard={}))
        self.core.read_namespaced_limit_range.return_value = Obj(spec=Obj(limits=[]))
        with self.assertRaises(CreationError) as error:
            ensure_protection(self.core, 'alice', self.quota)
        self.assertEqual(error.exception.status, 409)

    def test_configured_resource_protection_is_accepted(self):
        hard = {'requests.cpu': '2', 'limits.cpu': '2', 'requests.memory': '2Gi', 'limits.memory': '2Gi',
                'requests.storage': '20Gi', 'pods': '3', 'persistentvolumeclaims': '3'}
        self.core.read_namespaced_resource_quota.return_value = Obj(spec=Obj(hard=hard))
        self.core.read_namespaced_limit_range.return_value = Obj(spec=Obj(limits=[
            Obj(type='Container', min={'cpu': '0.25', 'memory': '268435456'},
                max={'cpu': f'{settings.instance_max_cpu_millicores}m', 'memory': f'{settings.instance_max_memory_mib}Mi'}),
            Obj(type='PersistentVolumeClaim', min={'storage': '1073741824'}, max={'storage': f'{settings.instance_max_storage_gib}Gi'})]))
        ensure_protection(self.core, 'alice', self.quota)

    def test_different_minimums_and_maximums_are_rejected(self):
        hard = {'requests.cpu': '2', 'limits.cpu': '2', 'requests.memory': '2Gi', 'limits.memory': '2Gi',
                'requests.storage': '20Gi', 'pods': '3', 'persistentvolumeclaims': '3'}
        self.core.read_namespaced_resource_quota.return_value = Obj(spec=Obj(hard=hard))
        for kind, bound, key, value in [
            ('Container', 'min', 'cpu', '251m'), ('Container', 'min', 'memory', '255Mi'),
            ('PersistentVolumeClaim', 'min', 'storage', '2Gi'),
            ('Container', 'max', 'cpu', f'{settings.instance_max_cpu_millicores - 1}m'),
            ('Container', 'max', 'memory', f'{settings.instance_max_memory_mib - 1}Mi'),
            ('PersistentVolumeClaim', 'max', 'storage', f'{settings.instance_max_storage_gib - 1}Gi'),
        ]:
            with self.subTest(kind=kind, bound=bound, resource=key):
                container = Obj(type='Container', min={'cpu': '250m', 'memory': '256Mi'},
                    max={'cpu': f'{settings.instance_max_cpu_millicores}m', 'memory': f'{settings.instance_max_memory_mib}Mi'})
                pvc = Obj(type='PersistentVolumeClaim', min={'storage': '1Gi'}, max={'storage': f'{settings.instance_max_storage_gib}Gi'})
                getattr(container if kind == 'Container' else pvc, bound)[key] = value
                self.core.read_namespaced_limit_range.return_value = Obj(spec=Obj(limits=[container, pvc]))
                with self.assertRaises(CreationError) as error:
                    ensure_protection(self.core, 'alice', self.quota)
                self.assertEqual(error.exception.code, 'resource_quota_mismatch')
