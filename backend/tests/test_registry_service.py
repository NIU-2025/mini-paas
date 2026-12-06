import unittest

import httpx

from app.services.registry_service import list_registry_images, RegistryError


class RegistryTests(unittest.TestCase):
    def test_pagination_filters_platform_images_and_reads_tags(self):
        def respond(request):
            if request.url.path == '/v2/_catalog' and not request.url.query:
                return httpx.Response(200, json={'repositories': ['mini-paas/mini-paas-backend', 'mini-paas/workloads/python-ssh']},
                    headers={'Link': '</v2/_catalog?last=python>; rel="next"'})
            if request.url.path == '/v2/_catalog':
                return httpx.Response(200, json={'repositories': ['mini-paas/workloads/ubuntu-ssh']})
            if request.url.path.endswith('/python-ssh/tags/list'):
                return httpx.Response(200, json={'name': 'mini-paas/workloads/python-ssh', 'tags': ['3.11.15']})
            return httpx.Response(200, json={'name': 'mini-paas/workloads/ubuntu-ssh', 'tags': None})
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            result = list_registry_images(client, 'http://registry:5000', 'registry:5000', 'mini-paas/workloads/')
        self.assertEqual(result, [{'repository': 'mini-paas/workloads/python-ssh', 'tag': '3.11.15',
                                   'image_ref': 'registry:5000/mini-paas/workloads/python-ssh:3.11.15'}])

    def test_rejects_pagination_link_to_another_host(self):
        def respond(request):
            return httpx.Response(200, json={'repositories': []}, headers={'Link': '<http://evil.test/v2/_catalog>; rel="next"'})
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            with self.assertRaises(RegistryError):
                list_registry_images(client, 'http://registry:5000', 'registry:5000', 'mini-paas/workloads/')
