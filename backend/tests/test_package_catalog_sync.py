"""Small in-memory catalog and Kubernetes fakes. No cluster or package downloads."""
import base64
import gzip
import io
import runpy
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import yaml

from app.services import package_catalog_sync as catalog


def packages(count=1000):
    rows = [b'ca-certificates 1', b'coreutils 1', b'bash 1', b'libstdc++6 1:2.3-4']
    rows.extend(f'pkg-{i} 1'.encode() for i in range(count))
    return b'\n'.join(rows) + b'\n'


class CatalogSyncTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.api = Mock()
        self.current = SimpleNamespace(binary_data=None, metadata=SimpleNamespace(resource_version='17'))
        self.api.read_namespaced_config_map.return_value = self.current

    def sync(self, raw):
        (self.directory / 'noble').write_bytes(raw)
        catalog.sync_one(self.api, 'niu-service', 'noble', self.directory)

    def test_initialize_and_change(self):
        self.sync(packages())
        name, ns, body = self.api.patch_namespaced_config_map.call_args.args
        self.assertEqual((name, ns), ('build-noble', 'niu-service'))
        self.assertEqual(body['metadata']['resourceVersion'], '17')
        data = gzip.decompress(base64.b64decode(body['binaryData']['noble.gz']))
        self.assertEqual(data, catalog.normalize(packages()))
        self.assertEqual(body['metadata']['annotations']['mini-paas.io/catalog-sha256'], sha256(data).hexdigest())
        self.current.binary_data = body['binaryData']
        self.sync(packages().replace(b'bash 1', b'bash 2'))
        encoded = self.api.patch_namespaced_config_map.call_args.args[2]['binaryData']['noble.gz']
        self.assertIn(b'bash 2\n', gzip.decompress(base64.b64decode(encoded)))

    def test_skip_equivalent_legacy_index_without_annotations(self):
        self.current.binary_data = {'noble.gz': base64.b64encode(gzip.compress(packages(), mtime=123)).decode()}
        self.sync(b'\n'.join(reversed(packages().splitlines())))
        self.api.patch_namespaced_config_map.assert_not_called()

    def test_reject_incomplete_conflicting_or_oversized_lists(self):
        self.current.binary_data = {'noble.gz': catalog.encode_catalog(packages(2000))}
        for raw in (b'bash 1\n', packages(2000) + b'broken\n', packages(2000) + b'bash 2\n', packages()):
            with self.assertRaises(ValueError):
                self.sync(raw)
        with patch.object(catalog.gzip, 'compress', return_value=b'a' * 1_000_001):
            with self.assertRaises(ValueError):
                self.sync(packages(2001))
        self.api.patch_namespaced_config_map.assert_not_called()

    def test_missing_file_and_api_failure_do_not_block_other_distros(self):
        for distro in ('jammy', 'bookworm', 'alpine321'):
            (self.directory / distro).write_bytes(packages())
        self.api.read_namespaced_config_map.side_effect = [TimeoutError(), self.current, self.current]
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(catalog.sync_all(self.api, 'niu-service', self.directory), 1)
        self.assertEqual([c.args[0] for c in self.api.patch_namespaced_config_map.call_args_list],
                         ['build-bookworm', 'build-alpine321'])

    def test_alpine_collectors_use_same_latest_version_query(self):
        # Alpine 3.21 publishes dotnet-host 8 and 9 together. Only APK should select the winner.
        path = Path(__file__).resolve().parents[2] / 'deploy/kubernetes'
        docs = yaml.safe_load_all((path / 'backend/package-catalog-cronjob.yaml').read_text(encoding='utf8'))
        cron = next(doc for doc in docs if doc['kind'] == 'CronJob')
        pod = cron['spec']['jobTemplate']['spec']['template']['spec']
        fetch = next(c for c in pod['initContainers'] if c['name'] == 'fetch-alpine321')
        script = path / 'build/catalog.py'
        selected = packages() + b'dotnet-host 9.0.17-r0\n'
        with patch('sys.argv', [str(script), 'alpine321']), redirect_stdout(io.StringIO()), \
                patch('subprocess.check_output', return_value=selected) as docker:
            runpy.run_path(str(script))
        args = docker.call_args.args[0]
        self.assertIn(fetch['image'], args)
        query = args[-1].splitlines()[-1]
        self.assertTrue(query.startswith("apk search '*' |"))
        self.assertIn(query + ' > /catalog/alpine321.tmp', fetch['args'][0])
        with self.assertRaisesRegex(ValueError, 'conflicting versions'):
            catalog.normalize(selected + b'dotnet-host 8.0.27-r0\n')

    def test_monthly_manifest_matches_backend_mounts_and_limits_permissions(self):
        path = Path(__file__).resolve().parents[2] / 'deploy/kubernetes/backend'
        docs = list(yaml.safe_load_all((path / 'package-catalog-cronjob.yaml').read_text(encoding='utf8')))
        names = {'build-' + distro for distro in catalog.DISTROS}
        self.assertEqual({r['metadata']['name'] for r in docs if r['kind'] == 'ConfigMap'}, names)
        role = next(r for r in docs if r['kind'] == 'Role')
        self.assertEqual(set(role['rules'][0]['resourceNames']), names)
        self.assertEqual(set(role['rules'][0]['verbs']), {'patch', 'get'})
        spec = docs[-1]['spec']
        self.assertEqual((spec['schedule'], spec['timeZone'], spec['concurrencyPolicy']),
                         ('0 3 1 * *', 'Asia/Shanghai', 'Forbid'))
        pod = spec['jobTemplate']['spec']['template']['spec']
        self.assertFalse(pod['automountServiceAccountToken'])
        self.assertEqual({c['name'] for c in pod['initContainers']}, {'fetch-' + d for d in catalog.DISTROS})
        for container in pod['initContainers']:
            self.assertEqual([m['name'] for m in container['volumeMounts']], ['catalog'])
        backend = yaml.safe_load((path / 'deployment.yaml').read_text(encoding='utf8'))
        volumes = backend['spec']['template']['spec']['volumes']
        sources = next(v for v in volumes if v['name'] == 'package-catalog')['projected']['sources']
        self.assertEqual({s['configMap']['name'] for s in sources}, names)
