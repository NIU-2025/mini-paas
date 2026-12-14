import hashlib
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx

from app.core.config import settings
from app.services.image_size_service import image_sizes, _manifest_size


class ImageSizeTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.multiple(settings, registry_api_url='http://registry.test:5000',
            registry_image_prefix='REGISTRY.TEST:5000', registry_repository_prefix='mini-paas/workloads/',
            registry_username='builder', registry_password='example'))
        self.ref = 'REGISTRY.TEST:5000/mini-paas/workloads/dev'
        self.body = json.dumps({'schemaVersion': 2, 'config': {'size': 710},
                                'layers': [{'size': 1000}, {'size': 2000}]}).encode()
        self.digest = 'sha256:' + hashlib.sha256(self.body).hexdigest()

    async def query(self, refs, handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch('app.services.image_size_service.httpx.AsyncClient', return_value=client):
            return await image_sizes(refs)

    async def test_private_digest_and_tag_without_downloading_layers(self):
        paths = []

        def handler(request):
            self.assertEqual(request.url.host, 'registry.test')
            self.assertTrue(request.headers['authorization'].startswith('Basic '))
            paths.append(request.url.path)
            return httpx.Response(200, content=self.body)

        refs = [self.ref + ':fp-123@' + self.digest, self.ref + ':latest']
        result = await self.query(refs + refs, handler)
        self.assertEqual(result, dict.fromkeys(refs, 3710))
        self.assertCountEqual(paths, ['/v2/mini-paas/workloads/dev/manifests/' + v
                                      for v in (self.digest, 'latest')])

    async def test_hub_selects_linux_amd64_without_registry_credentials(self):
        def handler(request):
            if request.url.host == 'auth.docker.io':
                self.assertNotIn('authorization', request.headers)
                return httpx.Response(200, json={'token': 'public'})
            self.assertEqual(request.url.host, 'registry-1.docker.io')
            self.assertEqual(request.headers['authorization'], 'Bearer public')
            if request.url.path == '/v2/library/nginx/manifests/latest':
                return httpx.Response(200, json={'manifests': [
                    {'platform': {'os': 'linux', 'architecture': 'arm64'}, 'size': 42},
                    {'platform': {'os': 'linux', 'architecture': 'amd64'}, 'digest': self.digest, 'size': 55}]})
            self.assertTrue(request.url.path.endswith('/manifests/' + self.digest))
            return httpx.Response(200, content=self.body)

        self.assertEqual(await self.query(['nginx:latest'], handler), {'nginx:latest': 3710})

    async def test_invalid_foreign_and_unavailable_images_do_not_block_results(self):
        def handler(request):
            self.assertEqual(request.url.host, 'registry.test')
            if request.url.path.endswith('/missing'):
                return httpx.Response(404)
            if request.url.path.endswith('/slow'):
                raise httpx.ReadTimeout('timeout')
            self.assertTrue(request.url.path.endswith('/valid'))
            return httpx.Response(200, content=self.body)

        invalid = [self.ref + ':missing', self.ref + ':slow', self.ref + '/../other', 'other.test/image:1',
                   'REGISTRY.TEST:5000/mini-paas/backend:latest']
        good = self.ref + ':valid'
        result = await self.query(invalid + [good], handler)
        self.assertEqual(result, {**dict.fromkeys(invalid), good: 3710})
        for value in (-1, True, None, '123'):
            self.assertIsNone(_manifest_size({'schemaVersion': 2, 'config': {'size': 1}, 'layers': [{'size': value}]}))
