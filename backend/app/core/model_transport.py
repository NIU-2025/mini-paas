"""Validated direct connections or explicitly authorized trusted proxy tunnels."""
import asyncio
import json
import ipaddress
import os
import socket
import ssl
from threading import Lock
from urllib.parse import urlsplit

import certifi
import httpcore
import httpx


class ModelDestinationError(ValueError):
    pass


def network_error_message(error):
    """Return a bounded diagnostic without URLs, credentials or provider content."""
    chain, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        chain.append(error)
        error = error.__cause__ or error.__context__
    for item in chain:
        if isinstance(item, ModelDestinationError):
            return str(item)
    if any(isinstance(item, ssl.SSLError) or 'CERTIFICATE_VERIFY_FAILED' in str(item) for item in chain):
        return '模型服务 TLS 握手或证书校验失败，请检查证书与代理配置'
    if any(isinstance(item, socket.gaierror) for item in chain):
        return '模型服务或代理域名解析失败，请检查 DNS 配置'
    if any(isinstance(item, httpx.ProxyError) for item in chain):
        return '模型代理连接或认证失败，请管理员检查代理配置'
    if any(isinstance(item, (httpx.TimeoutException, TimeoutError)) for item in chain):
        return '模型服务连接或响应超时，请检查网络与代理'
    from app.core.config import settings
    if settings.model_service_network_mode == 'proxy':
        return '通过模型代理连接失败，请检查代理是否运行及其出口网络'
    return '模型服务直连失败，请检查网络；需要代理时请管理员配置显式代理'


def configured_proxy(policy):
    """Only administrator-approved origins may delegate DNS to the trusted proxy."""
    from app.core.config import settings
    if settings.model_service_network_mode == 'direct':
        return None
    if settings.model_service_network_mode != 'proxy':
        raise ModelDestinationError('模型网络模式无效，请管理员检查配置')
    value = settings.model_service_proxy_url.get_secret_value()
    try:
        proxy = urlsplit(value)
        if (proxy.scheme not in ('http', 'https') or not proxy.hostname or not proxy.port
                or proxy.path not in ('', '/') or proxy.query or proxy.fragment):
            raise ValueError
        hosts = json.loads(settings.model_service_proxy_allowed_hosts)
        if not isinstance(hosts, list) or not hosts or any(not isinstance(host, str) for host in hosts):
            raise ValueError
    except (ValueError, TypeError):
        raise ModelDestinationError('模型代理配置无效，需要代理 URL 和明确的目标 host:port 白名单') from None
    if f'{policy.host}:{policy.port}' not in hosts:
        raise ModelDestinationError('模型目标未获管理员代理授权，请检查代理目标白名单')
    if policy.host == 'localhost' or policy.host.endswith(('.localhost', '.local', '.internal')):
        raise ModelDestinationError('模型代理禁止访问本机或内部域名')
    try:
        ipaddress.ip_address(policy.host)
    except ValueError:
        pass
    else:
        policy.addresses(policy.host, policy.port)
    try:
        return httpx.Proxy(value, ssl_context=_context() if proxy.scheme == 'https' else None)
    except (ValueError, httpx.InvalidURL):
        raise ModelDestinationError('模型代理 URL 无效，请管理员检查配置') from None


def check_request(request, policy):
    if request.url.scheme != 'https' or request.url.host.rstrip('.').lower() != policy.host or (request.url.port or 443) != policy.port:
        raise ModelDestinationError('模型请求目标与已校验地址不一致')


class ModelHTTPTransport(httpx.HTTPTransport):
    def __init__(self, policy, **kwargs):
        self.policy = policy
        super().__init__(**kwargs)

    def handle_request(self, request):
        check_request(request, self.policy)
        return super().handle_request(request)


class ModelAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    def __init__(self, policy, **kwargs):
        self.policy = policy
        super().__init__(**kwargs)

    async def handle_async_request(self, request):
        check_request(request, self.policy)
        return await super().handle_async_request(request)


def trusted_destination(host, port):
    """Only explicit host:port and CIDR pairs configured by an admin are trusted."""
    from app.core.config import settings
    try:
        mapping = json.loads(settings.model_service_trusted_targets)
        if not isinstance(mapping, dict):
            raise ValueError
        networks = mapping.get(f'{host.lower()}:{port}', [])
        if not isinstance(networks, list) or any(not isinstance(item, str) for item in networks):
            raise ValueError
        return tuple(networks)
    except (ValueError, TypeError, AttributeError):
        raise ModelDestinationError('invalid trusted destination configuration') from None


class ModelDestinationPolicy:
    def __init__(self, endpoint, *, trusted_networks=(), resolver=None, blocked_addresses=()):
        parsed = urlsplit(endpoint)
        try: port = parsed.port if parsed.port is not None else 443
        except ValueError: raise ModelDestinationError('invalid destination') from None
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or
                parsed.password is not None or parsed.query or parsed.fragment):
            raise ModelDestinationError('invalid destination')
        self.host = parsed.hostname.rstrip('.').lower()
        self.port = port
        self.resolver = resolver or socket.getaddrinfo
        self.blocked_addresses = set(blocked_addresses)
        if os.environ.get('KUBERNETES_SERVICE_HOST'):
            self.blocked_addresses.add(os.environ['KUBERNETES_SERVICE_HOST'])
        trusted_networks = tuple(trusted_networks) or trusted_destination(self.host, port)
        if port == 0 or (port != 443 and not trusted_networks):
            raise ModelDestinationError('invalid destination')
        self.trusted_networks = tuple(ipaddress.ip_network(value,strict=True) for value in trusted_networks)
        if any(network.prefixlen == 0 for network in self.trusted_networks):
            raise ModelDestinationError('invalid trusted network')

    def addresses(self, host, port):
        if host.rstrip('.').lower() != self.host or port != self.port:
            raise ModelDestinationError('destination changed')
        try:
            records = self.resolver(host,port,type=socket.SOCK_STREAM)
            addresses = []
            for family, _, _, _, address in records:
                if family not in (socket.AF_INET,socket.AF_INET6):
                    raise ValueError
                if family == socket.AF_INET6 and len(address) > 3 and address[3]:
                    raise ValueError
                ip = ipaddress.ip_address(address[0])
                if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                    ip = ip.ipv4_mapped
                if ip in ipaddress.ip_network('198.18.0.0/15') or ip in ipaddress.ip_network('2001:2::/48'):
                    raise ModelDestinationError('检测到代理 Fake-IP，直连模式拒绝该地址；请使用真实 DNS 或配置模型显式代理')
                if (str(ip) in self.blocked_addresses or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved):
                    raise ValueError
                if (not ip.is_global or self.trusted_networks) and not any(
                        ip.version == net.version and ip in net for net in self.trusted_networks):
                    raise ValueError
                addresses.append(str(ip))
            if not addresses:
                raise ValueError
            return tuple(dict.fromkeys(addresses))
        except ModelDestinationError:
            raise
        except socket.gaierror:
            raise ModelDestinationError('模型服务域名解析失败，请检查 DNS 配置') from None
        except (OSError, ValueError, TypeError, IndexError):
            raise ModelDestinationError('模型目标地址被安全策略拒绝或无法解析') from None


class CheckedSyncBackend(httpcore.NetworkBackend):
    def __init__(self, policy, delegate=None):
        self.policy = policy
        self.delegate = delegate or httpcore.SyncBackend()

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        address = self.policy.addresses(host,port)[0]
        return self.delegate.connect_tcp(address,port,timeout=timeout,local_address=local_address,socket_options=socket_options)

    def connect_unix_socket(self, *args, **kwargs):
        raise ModelDestinationError('unsupported transport')

    def sleep(self, seconds):
        return self.delegate.sleep(seconds)


class CheckedAsyncBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, policy, delegate=None):
        self.policy = policy
        self.delegate = delegate or httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        addresses = await asyncio.wait_for(asyncio.to_thread(self.policy.addresses,host,port),timeout=min(timeout or 5,5))
        return await self.delegate.connect_tcp(addresses[0],port,timeout=timeout,local_address=local_address,socket_options=socket_options)

    async def connect_unix_socket(self, *args, **kwargs):
        raise ModelDestinationError('unsupported transport')

    async def sleep(self, seconds):
        return await self.delegate.sleep(seconds)


_tls_lock = Lock()
_tls_context = None


def _context():
    # Share only the fixed CA trust store. Credentials, policies and cookies remain per client.
    global _tls_context
    with _tls_lock:
        if _tls_context is None:
            _tls_context = ssl.create_default_context(cafile=certifi.where())
        return _tls_context


def checked_sync_client(endpoint, *, trusted_networks=(), timeout=30):
    """Construct a sync client with connection-time DNS verification."""
    policy = ModelDestinationPolicy(endpoint, trusted_networks=trusted_networks)
    context = _context()
    limits = httpx.Limits(max_connections=4, max_keepalive_connections=2)
    proxy = configured_proxy(policy)
    sync = ModelHTTPTransport(policy, verify=context, proxy=proxy, trust_env=False, limits=limits, retries=0)
    if proxy is None:
        sync._pool.close()
        sync._pool = httpcore.ConnectionPool(ssl_context=context, max_connections=4, max_keepalive_connections=2,
            retries=0, network_backend=CheckedSyncBackend(policy))
    return httpx.Client(transport=sync, trust_env=False, follow_redirects=False, timeout=timeout)


def checked_clients(endpoint, *, trusted_networks=(), timeout=30):
    """Use the same explicit network policy for sync and streaming requests."""
    policy = ModelDestinationPolicy(endpoint,trusted_networks=trusted_networks)
    context = _context()
    limits = httpx.Limits(max_connections=4,max_keepalive_connections=2)
    proxy = configured_proxy(policy)
    async_transport = ModelAsyncHTTPTransport(policy,verify=context,proxy=proxy,trust_env=False,limits=limits,retries=0)
    if proxy is None:
        async_transport._pool = httpcore.AsyncConnectionPool(ssl_context=context,max_connections=4,max_keepalive_connections=2,
            retries=0,network_backend=CheckedAsyncBackend(policy))
    return (checked_sync_client(endpoint, trusted_networks=trusted_networks, timeout=timeout),
            httpx.AsyncClient(transport=async_transport,trust_env=False,follow_redirects=False,timeout=timeout))
