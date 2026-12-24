import os
import socket
import unittest
import asyncio
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch
import httpx
from pydantic import SecretStr

os.environ.setdefault('DB_PASSWORD','offline')
from app.core.model_transport import (ModelDestinationError, ModelDestinationPolicy, CheckedSyncBackend,
    checked_sync_client, checked_clients, network_error_message)
from app.core.config import settings
from app.services.personal_model_config import validate_endpoint, ModelConfigError


def answer(*ips):
    return lambda *_args,**_kwargs: [(socket.AF_INET,socket.SOCK_STREAM,6,'',(ip,443)) for ip in ips]


class ModelTransportTests(unittest.TestCase):
    def test_fake_ip_and_dns_failures_have_distinct_safe_errors(self):
        for address in ('198.18.0.217', '2001:2::97'):
            policy = ModelDestinationPolicy('https://models.example.test', resolver=answer(address))
            with self.assertRaisesRegex(ModelDestinationError, 'Fake-IP'):
                policy.addresses(policy.host, 443)
        policy = ModelDestinationPolicy('https://models.example.test',
            resolver=Mock(side_effect=socket.gaierror('secret-dns-details')))
        with self.assertRaisesRegex(ModelDestinationError, '域名解析失败'):
            policy.addresses(policy.host, 443)
        error = httpx.ConnectError('secret-provider-content')
        error.__cause__ = ssl.SSLCertVerificationError('secret-certificate-content')
        self.assertIn('TLS', network_error_message(error))
        self.assertNotIn('secret', network_error_message(error))

    def test_proxy_requires_explicit_origin_and_valid_admin_config(self):
        with patch.multiple(settings, model_service_network_mode='proxy',
                model_service_proxy_url=SecretStr('http://127.0.0.1:7897'),
                model_service_proxy_allowed_hosts='["allowed.example:443"]'):
            for endpoint in ('https://other.example', 'https://allowed.example:8443',
                             'https://127.0.0.1', 'http://allowed.example'):
                with self.assertRaises(ModelDestinationError):
                    checked_sync_client(endpoint)
            with patch.object(settings, 'model_service_proxy_url', SecretStr('socks5://127.0.0.1:7897')):
                with self.assertRaises(ModelDestinationError):
                    checked_sync_client('https://allowed.example')

    def test_sync_async_proxy_connect_uses_target_hostname_and_never_sends_model_key_to_proxy(self):
        requests = []
        class Proxy(BaseHTTPRequestHandler):
            def do_CONNECT(self):
                requests.append((self.path, dict(self.headers)))
                self.send_error(502)
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.multiple(settings, model_service_network_mode='proxy',
                    model_service_proxy_url=SecretStr('http://127.0.0.1:%d' % server.server_port),
                    model_service_proxy_allowed_hosts='["models.example.test:443"]'), \
                 patch.object(ModelDestinationPolicy, 'addresses', side_effect=AssertionError('target DNS must use proxy')):
                with checked_sync_client('https://models.example.test/v1', timeout=2) as client:
                    with self.assertRaises(httpx.ProxyError):
                        client.get('https://models.example.test/v1', headers={'Authorization':'Bearer private-key'})
                    with self.assertRaises(ModelDestinationError):
                        client.get('https://different.example/v1')
                async def check():
                    sync, client = checked_clients('https://models.example.test/v1', timeout=2)
                    try:
                        async with client:
                            with self.assertRaises(httpx.ProxyError):
                                await client.get('https://models.example.test/v1',
                                                 headers={'Authorization':'Bearer private-key'})
                    finally:
                        sync.close()
                asyncio.run(check())
            self.assertEqual(len(requests), 2)
            self.assertTrue(all(target == 'models.example.test:443' for target, _ in requests))
            self.assertNotIn('private-key', str(requests))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_rejects_sensitive_and_mixed_dns_answers(self):
        for ips in [('127.0.0.1',),('169.254.169.254',),('8.8.8.8','127.0.0.1'),('10.0.0.10',)]:
            policy=ModelDestinationPolicy('https://models.example.test/v1',resolver=answer(*ips))
            with self.assertRaises(ModelDestinationError): policy.addresses('models.example.test',443)

    def test_connects_to_checked_ip_and_rechecks_each_connection(self):
        dns=Mock(side_effect=[answer('8.8.8.8')(),answer('127.0.0.1')()])
        policy=ModelDestinationPolicy('https://models.example.test/v1',resolver=dns)
        delegate=Mock();backend=CheckedSyncBackend(policy,delegate)
        backend.connect_tcp('models.example.test',443,timeout=3)
        self.assertEqual(delegate.connect_tcp.call_args.args[:2],('8.8.8.8',443))
        with self.assertRaises(ModelDestinationError): backend.connect_tcp('models.example.test',443,timeout=3)
        with self.assertRaises(ModelDestinationError): policy.addresses('other.example.test',443)
        self.assertEqual(delegate.connect_tcp.call_count,1)

    def test_private_network_requires_explicit_allowance_and_sensitive_ips_remain_blocked(self):
        policy=ModelDestinationPolicy('https://models.example.test',trusted_networks=['10.8.0.0/16'],resolver=answer('10.8.1.2'))
        self.assertEqual(policy.addresses('models.example.test',443),('10.8.1.2',))
        policy=ModelDestinationPolicy('https://models.example.test',trusted_networks=['10.8.0.0/16'],
            resolver=answer('10.8.1.2'),blocked_addresses=['10.8.1.2'])
        with self.assertRaises(ModelDestinationError): policy.addresses('models.example.test',443)
        with self.assertRaises(ModelDestinationError): ModelDestinationPolicy('http://models.example.test')

    def test_configured_trusted_host_and_port_are_narrowly_scoped(self):
        with patch.object(settings, 'model_service_trusted_targets', '{"model.internal:8443":["10.8.0.0/16"]}'):
            self.assertEqual(validate_endpoint('https://model.internal:8443/v1'), 'https://model.internal:8443/v1')
            policy = ModelDestinationPolicy('https://model.internal:8443/v1', resolver=answer('10.8.1.2'))
            self.assertEqual(policy.addresses('model.internal', 8443), ('10.8.1.2',))
            with self.assertRaises(ModelConfigError): validate_endpoint('https://other.internal:8443/v1')
            blocked = ModelDestinationPolicy('https://model.internal:8443/v1', resolver=answer('127.0.0.1'))
            with self.assertRaises(ModelDestinationError): blocked.addresses('model.internal', 8443)
