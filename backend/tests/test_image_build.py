"""Offline tests: no DB server, cluster, model, package index or registry required."""
from pathlib import Path
import tomllib
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from pydantic import ValidationError
import yaml
from app.agent.prompts.manager import load_prompt
from app.agent.tools.platform import build_registry
from app.core.config import settings
from app.models import ImageBuildTask
from app.schemas.image_build import BuildSpec
from app.services import image_build_service as service
from app.services.image_build_executor import Executor, RegistryCheckError, render, manifest
from app.services.image_build_fingerprint import fingerprint
from app.services.image_build_reconciler import advance, scan_report
from app.services.image_build_registry import BuildError, pod_registry_endpoint, registry_client


def inputs():
    return {'base': 'ubuntu:24.04', 'platform': 'linux/amd64', 'distro': 'noble',
            'base_ref': 'docker.io/library/ubuntu@sha256:' + 'a' * 64, 'builder': settings.build_image,
            'steps': [], 'ssh': True, 'packages': ['git=1.0'], 'generator': '1'}


class BuildTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(settings, 'registry_api_url', 'https://registry.example'))

    def test_boundary(self):
        for data in [{'target_image_ref': 'other'}, {'system_packages': ['git;id']},
                     {'custom_steps': [{'name': 'a', 'run': 'echo token=abc'}]},
                     {'custom_steps': [{'name': 'a', 'run': 'cat /var/run/docker.sock'}]},
                     {'base_image': {'name': 'example.org/my/base'}}, {'features': {'ssh': 'true'}}]:
            with self.assertRaises(ValidationError):
                BuildSpec.model_validate(data)

    def test_context_and_fingerprint(self):
        r = inputs()
        original = fingerprint(r, render(r))
        self.assertEqual(original, fingerprint(dict(reversed(list(r.items()))), render(r)))
        r['steps'] = [{'run': 'echo ok\n# FROM other', 'name': 'install', 'shell': 'sh', 'timeout_seconds': 40}]
        files = render(r)
        self.assertNotIn('FROM other', files['Dockerfile'])
        self.assertEqual(files['step-0'], 'echo ok\n# FROM other\n')
        self.assertNotEqual(original, fingerprint(r, files))
        for asset in ('entrypoint.sh', 'sshd_config'):
            common = Path(__file__).resolve().parents[2] / 'image' / 'common' / asset
            self.assertEqual(files[asset].strip(), common.read_text(encoding='utf8').strip())

    def test_job_is_isolated_and_deterministic(self):
        task = SimpleNamespace(id=5, attempt_count=2, build_fingerprint='b'*64,
                               resolved_spec=inputs(), target_image_ref='registry/workloads/image:fp')
        job = manifest(task)
        self.assertEqual(job['metadata']['name'], manifest(task)['metadata']['name'])
        pod = job['spec']['template']['spec']
        self.assertFalse(pod['automountServiceAccountToken'])
        self.assertTrue(all('hostPath' not in item for item in pod['volumes']))
        self.assertFalse(pod['containers'][0]['securityContext']['privileged'])
        self.assertTrue(pod['containers'][0]['securityContext']['runAsNonRoot'])

    def test_rootless_build_uses_pod_user_namespace_and_private_process_sandbox(self):
        task = SimpleNamespace(id=5, attempt_count=1, build_fingerprint='a'*64, resolved_spec=inputs(),
                               target_image_ref='registry/workloads/dev:fp', image_digest='sha256:'+'a'*64)
        pod = manifest(task)['spec']['template']['spec']
        self.assertFalse(pod['hostUsers'])
        self.assertFalse(pod.get('hostPID', False))
        self.assertEqual(pod['nodeSelector']['mini-paas.io/build-node'], 'true')
        worker = pod['containers'][0]
        security = worker['securityContext']
        self.assertEqual(security['procMount'], 'Unmasked')
        self.assertEqual(security['capabilities']['add'], ['SETUID', 'SETGID'])
        self.assertNotIn('no-process-sandbox', str(worker))
        mounts = [m for m in worker['volumeMounts'] if m.get('subPath') == 'subids']
        self.assertEqual({m['mountPath'] for m in mounts}, {'/etc/subuid', '/etc/subgid'})
        self.assertTrue(all(m['readOnly'] and m['name'] == 'config' for m in mounts))
        path = Path(__file__).resolve().parents[2] / 'deploy/kubernetes/build/buildkit-config.yaml'
        data = yaml.safe_load(path.read_text(encoding='utf8'))['data']
        oci = tomllib.loads(data['buildkitd.toml'])['worker']['oci']
        self.assertFalse(oci['noProcessSandbox'])
        self.assertEqual(oci['max-parallelism'], 1)
        # Nested ID 0 maps to the builder. Map all IDs through nobody (65534)
        # without granting Pod root or leaving the default 65536-ID allocation.
        self.assertEqual(security['runAsUser'], security['runAsGroup'])
        mapped = {security['runAsUser']}
        for line in data['subids'].splitlines():
            user, start, length = line.split(':')
            self.assertEqual(user, 'user')
            ids = range(int(start), int(start) + int(length))
            self.assertTrue(mapped.isdisjoint(ids))
            mapped.update(ids)
        self.assertEqual(mapped, set(range(1, 65536)))
        scanner = manifest(task, scan=True)['spec']['template']['spec']
        self.assertNotIn('hostUsers', scanner)
        self.assertNotIn('procMount', scanner['containers'][0]['securityContext'])
        self.assertNotIn('subids', str(scanner))

    def test_release_resources_and_probes(self):
        root = Path(__file__).resolve().parents[2] / 'deploy/kubernetes'
        data = yaml.safe_load((root / 'configmap.yaml').read_text(encoding='utf8'))['data']
        task = SimpleNamespace(id=1, attempt_count=1, build_fingerprint='a'*64, resolved_spec=inputs(),
                               target_image_ref='registry/workloads/dev:fp', image_digest='sha256:'+'a'*64)
        with patch.multiple(settings, build_cpu=data['BUILD_CPU'], build_memory=data['BUILD_MEMORY'],
                            build_timeout_seconds=int(data['BUILD_TIMEOUT_SECONDS'])):
            for scan in (False, True):
                job = manifest(task, scan)['spec']
                limits = job['template']['spec']['containers'][0]['resources']['limits']
                self.assertEqual((limits['cpu'], limits['memory'], job['activeDeadlineSeconds']),
                                 ('1000m', '1536Mi', 3600))
        for file in ('backend/deployment.yaml', 'frontend/deployment.yaml', 'PostgreSQL/statefulset.yaml'):
            pod = yaml.safe_load((root / file).read_text(encoding='utf8'))['spec']['template']['spec']
            if file.startswith('PostgreSQL'):
                self.assertNotIn('nodeSelector', pod)
            else:
                self.assertEqual(pod['nodeSelector']['kubernetes.io/hostname'], 'k8s-worker1')
            probe = pod['containers'][0]['livenessProbe']
            self.assertEqual((probe['timeoutSeconds'], probe['failureThreshold']), (5, 5))

    @patch.object(settings, 'registry_api_url', 'http://registry.local:5000')
    @patch.object(settings, 'build_registry_secret', '')
    @patch.object(settings, 'registry_username', '')
    def test_anonymous_registry(self):
        with registry_client() as client:
            self.assertIsNone(client.auth)
        task = SimpleNamespace(id=5, attempt_count=1, build_fingerprint='a'*64, resolved_spec=inputs(),
                               target_image_ref='registry.local:5000/workloads/dev:fp', image_digest='sha256:'+'a'*64)
        for scan in (False, True):
            pod = manifest(task, scan)['spec']['template']['spec']
            worker = pod['containers'][0]
            env = {v['name']: v['value'] for v in worker['env']}
            self.assertNotIn('DOCKER_CONFIG', env)
            self.assertFalse(any('secret' in v for v in pod['volumes']))
            self.assertNotIn('/auth', [m['mountPath'] for m in worker['volumeMounts']])
            if scan:
                self.assertEqual(env['TRIVY_INSECURE'], 'true')
            else:
                self.assertEqual(env['TARGET'], task.target_image_ref)
                self.assertEqual({v['name'] for v in pod['volumes']}, {'context', 'config'})

    @patch.object(settings, 'registry_api_url', 'http://192.168.100.1:5000')
    @patch.object(settings, 'registry_image_prefix', 'DESKTOP-12UBIUV:5000')
    def test_registry_mapping_and_preflight(self):
        ref = 'DESKTOP-12UBIUV:5000/mini-paas/workloads/dev:fp'
        pod_ref = 'desktop-12ubiuv:5000/mini-paas/workloads/dev:fp'
        task = SimpleNamespace(id=1, attempt_count=1, build_fingerprint='a'*64, resolved_spec=inputs(),
                               target_image_ref=ref, image_digest='sha256:'+'a'*64)
        for secret in ('', 'build-registry'):
            with patch.object(settings, 'build_registry_secret', secret):
                for scan in (False, True):
                    pod = manifest(task, scan, cache_from=ref + 'Cache')['spec']['template']['spec']
                    self.assertEqual(pod['hostAliases'], [{'ip': '192.168.100.1', 'hostnames': ['desktop-12ubiuv']}])
                    worker = pod['containers'][0]
                    if scan:
                        self.assertNotIn('initContainers', pod)
                        self.assertEqual(worker['args'][-1], pod_ref.rsplit(':', 1)[0] + '@' + task.image_digest)
                        continue
                    self.assertEqual(task.target_image_ref, ref)
                    self.assertIn({'name': 'TARGET', 'value': pod_ref}, worker['env'])
                    self.assertIn({'name': 'CACHE_FROM', 'value': pod_ref + 'Cache'}, worker['env'])
                    check, = pod['initContainers']
                    self.assertEqual(check['name'], 'registry-check')
                    self.assertNotIn('volumeMounts', check)
                    self.assertFalse(check['securityContext']['allowPrivilegeEscalation'])
                    self.assertEqual({e['name']: e['value'] for e in check['env']}, {
                        'CHECK_URL': 'http://desktop-12ubiuv:5000/v2/', 'HAS_AUTH': 'yes' if secret else 'no'})
                    self.assertIn('--max-time 10', check['args'][0])

    def test_registry_endpoint_preserves_push_port_and_skips_invalid_aliases(self):
        for api, prefix, expected in [
            ('https://10.20.30.40:8443', 'Repo.example:5001', [{'ip': '10.20.30.40', 'hostnames': ['repo.example']}]),
            ('https://api.example', 'repo.example', []),
            ('https://10.20.30.40', '10.20.30.40:5000', []),
            ('https://127.0.0.1:5000', 'repo.example:5000', []),
        ]:
            with patch.multiple(settings, registry_api_url=api, registry_image_prefix=prefix):
                self.assertEqual(pod_registry_endpoint(), ('https://' + prefix.lower() + '/v2/', expected))
        for prefix in ('bad host:5000', 'host:65536', 'host:5000/path', 'host:5000;echo'):
            with patch.object(settings, 'registry_image_prefix', prefix), self.assertRaises(BuildError):
                pod_registry_endpoint()

    def test_registry_check_failure_is_visible_without_worker_logs(self):
        task = SimpleNamespace(status='building')
        executor = MagicMock(spec=Executor)
        executor.core = MagicMock()
        executor.ns = 'mini-paas-build'
        executor.logs.side_effect = lambda job, scan: Executor.logs(executor, job, scan)
        job = executor.read.return_value
        pod = MagicMock()
        pod.metadata.owner_references = [SimpleNamespace(uid=job.metadata.uid)]
        executor.core.list_namespaced_pod.return_value.items = [pod]
        for code, message in [(6, '解析'), (7, '端口'), (28, '超时'), (22, '响应异常'), (100, '拒绝访问')]:
            state = SimpleNamespace(terminated=SimpleNamespace(exit_code=code), waiting=None)
            pod.status.init_container_statuses = [SimpleNamespace(name='registry-check', state=state)]
            with self.assertRaisesRegex(RegistryCheckError, message):
                advance(None, task, None, executor)
            self.assertIn('尚未开始构建', task.log_tail)
        executor.core.read_namespaced_pod_log.assert_not_called()

    @patch.object(settings, 'build_registry_secret', 'private-auth')
    def test_authenticated_registry_mount_is_required(self):
        task = SimpleNamespace(id=5, attempt_count=1, build_fingerprint='a'*64, resolved_spec=inputs(),
                               target_image_ref='registry/workloads/dev:fp', image_digest='sha256:'+'a'*64)
        for scan in (False, True):
            pod = manifest(task, scan)['spec']['template']['spec']
            secret = next(v['secret'] for v in pod['volumes'] if v['name'] == 'auth')
            self.assertEqual(secret['secretName'], 'private-auth')
            self.assertFalse(secret.get('optional', False))
            self.assertEqual(secret['items'], [{'key': '.dockerconfigjson', 'path': 'config.json'}])
            self.assertIn({'name': 'DOCKER_CONFIG', 'value': '/auth'}, pod['containers'][0]['env'])

    @patch.object(settings, 'image_build_enabled', True)
    def test_permissions_and_prompt(self):
        registry = build_registry(enable_writes=True)
        self.assertFalse(any(t.resource_scope == 'platform' for t in registry.visible({'user'})))
        self.assertEqual(len([t for t in registry.visible({'admin'}) if t.resource_scope == 'platform']), 4)
        self.assertTrue(registry.get('prepare_image_build').requires_approval)
        self.assertFalse(build_registry().get('prepare_image_build').enabled)
        self.assertNotEqual(load_prompt(include_write=True)[1],
                            load_prompt(include_write=True, include_image_build=True)[1])

    @patch.object(settings, 'image_build_enabled', True)
    @patch.object(settings, 'registry_api_url', 'https://registry.example')
    @patch.object(service, 'inspect_image', return_value=None)
    @patch.object(service, 'resolve', side_effect=lambda spec: inputs())
    @patch.object(service, 'require_builder')
    def test_plan_and_confirmation(self, authorize, resolve, inspect):
        db, user = MagicMock(), SimpleNamespace(id=1, username='admin')
        db.scalar.return_value = None
        def flush():
            for call in db.add.call_args_list:
                if isinstance(call.args[0], ImageBuildTask):
                    call.args[0].id = 3
                    call.args[0].attempt_count = 0
        db.flush.side_effect = flush
        result = service.plan(db, user, BuildSpec.model_validate({'features': {'ssh': True}}))
        task, op = (call.args[0] for call in db.add.call_args_list)
        self.assertEqual(result['result'], 'new_build')
        self.assertEqual(task.status, 'awaiting_approval')
        db.get.return_value, db.scalar.return_value = task, op
        with self.assertRaises(BuildError):
            service.enqueue(db, user, op)
        original = task.target_image_ref
        task.target_image_ref += 'x'
        with self.assertRaises(BuildError):
            service.check_plan(task, op)
        task.target_image_ref = original
        service.decide(db, user, 3, 'confirm', op.operation_id)
        service.decide(db, user, 3, 'confirm', op.operation_id)
        self.assertEqual((task.status, task.attempt_count), ('queued', 1))
        self.assertIsNotNone(op.intent_committed_at)

    def test_scan_must_complete(self):
        with self.assertRaises(BuildError):
            scan_report('SCAN_START\n')
        result = scan_report('SCAN_START\nHIGH CVE-1 X\nCRITICAL CVE-2 Y\nSCAN_END')
        self.assertEqual((result['high'], result['critical']), (1, 1))
