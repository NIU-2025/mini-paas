"""Only configured registries and server-selected repositories are contacted."""
from app.services.system_logs import observe as observe_event
from hashlib import sha256
from ipaddress import ip_address
import re
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.services.registry_service import RegistryError

ACCEPT = ', '.join(('application/vnd.oci.image.index.v1+json', 'application/vnd.oci.image.manifest.v1+json',
                    'application/vnd.docker.distribution.manifest.list.v2+json',
                    'application/vnd.docker.distribution.manifest.v2+json'))
ENTRY = '/usr/local/bin/mini-paas-entrypoint'


class BuildError(ValueError):
    """Only safe, user-facing messages."""


def sources(value):
    for raw in value.split(','):
        url = raw.strip().rstrip('/')
        if not url:
            continue
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
            raise BuildError('请检查可信构建源配置')
        yield url


def registry_client():
    auth = (settings.registry_username, settings.registry_password) if settings.registry_username else None
    return httpx.Client(timeout=settings.registry_http_timeout_seconds, trust_env=False, auth=auth)


def _digest(resp, expected=None):
    actual = 'sha256:' + sha256(resp.content).hexdigest()
    if (expected and expected != actual) or resp.headers.get('docker-content-digest', actual) != actual:
        raise BuildError('Registry 摘要校验失败')
    return actual


def upstream(repo, tag, *, uv=False):
    for endpoint in sources('https://ghcr.io' if uv else settings.build_hub_sources):
        try:
            with httpx.Client(timeout=8, trust_env=False, headers={'Accept': ACCEPT}) as client:
                url = f'{endpoint}/v2/{repo}/manifests/'
                response = client.get(url + tag)
                if response.status_code == 401 and endpoint in ('https://registry-1.docker.io', 'https://ghcr.io'):
                    token_url, service = (('https://ghcr.io/token', 'ghcr.io') if uv else
                                          ('https://auth.docker.io/token', 'registry.docker.io'))
                    token = client.get(token_url, params={'service': service, 'scope': f'repository:{repo}:pull'},
                                       headers={'Accept': 'application/json'}).raise_for_status().json()['token']
                    client.headers['Authorization'] = 'Bearer ' + token
                    response = client.get(url + tag)
                manifest = response.raise_for_status().json()
                digest = _digest(response)
                if 'manifests' in manifest:
                    digest = next(m['digest'] for m in manifest['manifests']
                                  if m.get('platform', {}).get('os') == 'linux' and
                                  m['platform'].get('architecture') == 'amd64')
                    if not re.fullmatch('sha256:[a-f0-9]{64}', digest):
                        raise BuildError('基础镜像摘要无效')
                    _digest(client.get(url + digest).raise_for_status(), digest)
                elif 'config' not in manifest:
                    continue
                host = 'docker.io' if endpoint == 'https://registry-1.docker.io' else endpoint[8:]
                return f'{host}/{repo}@{digest}'
        except (httpx.HTTPError, KeyError, StopIteration, ValueError, TypeError):
            continue
    raise BuildError(f'无法解析 {repo}:{tag}，请检查基础镜像版本和镜像源')


def prefix():
    endpoint = urlsplit(settings.registry_api_url)
    if endpoint.scheme not in ('http', 'https') or not endpoint.hostname or endpoint.username or endpoint.query or endpoint.fragment:
        raise BuildError('Registry API 地址无效，凭据应由 Secret 注入')
    host = settings.registry_image_prefix
    if not re.fullmatch(r'[a-zA-Z0-9.-]+(:[0-9]+)?', host) or settings.registry_repository_prefix != 'mini-paas/workloads/':
        raise BuildError('请检查平台 Registry 地址和 workloads 路径')
    return host + '/mini-paas/workloads/'


def pod_registry_endpoint():
    """Use the push authority for HTTP/TLS. Pin only that hostname to the configured API IP."""
    authority = prefix().split('/', 1)[0]
    api = urlsplit(settings.registry_api_url)
    target = urlsplit('//' + authority)
    hostname = target.hostname
    try:
        if not hostname or target.port == 0 or api.port == 0:
            raise ValueError
    except ValueError as exc:
        raise BuildError('镜像仓库地址或端口无效，请检查仓库配置。') from exc
    # Kubernetes hostAliases must be lowercase. Some container resolvers match
    # /etc/hosts case-sensitively, even though DNS names ignore case.
    url = f'{api.scheme}://{authority.lower()}/v2/'
    try:
        address = ip_address(api.hostname)
    except ValueError:
        return url, []  # A DNS-based API endpoint can change addresses.
    if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
        return url, []
    try:
        ip_address(hostname)
    except ValueError:
        if len(hostname) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part)
                                          for part in hostname.split('.')):
            raise BuildError('镜像仓库主机名无效，请检查仓库配置。')
        return url, [{'ip': str(address), 'hostnames': [hostname]}]
    return url, []


@observe_event('registry', 'registry', success='completed')
def inspect_image(ref, fingerprint, ssh):
    """None means the tag is absent. Any other failure must prevent an overwrite."""
    if ref.split(':')[-1] != 'fp-' + fingerprint:
        raise BuildError('镜像标签与指纹不匹配')
    if not ref.startswith(prefix()) or not re.fullmatch(r'[a-z0-9.-]+:fp-[a-f0-9]{64}', ref[len(prefix()):]):
        raise BuildError('构建目标地址无效')
    repo, tag = ref.split('/', 1)[1].rsplit(':', 1)
    url = settings.registry_api_url.rstrip('/') + '/v2/' + repo
    try:
        with registry_client() as client:
            response = client.get(url + '/manifests/' + tag, headers={'Accept': ACCEPT})
            if response.status_code == 404:
                return None
            response.raise_for_status()
            digest = _digest(response)
            manifest = response.json()
            if manifest.get('schemaVersion') != 2 or not manifest.get('layers'):
                raise BuildError('Registry Manifest 不完整')
            config_digest = manifest['config']['digest']
            if not re.fullmatch('sha256:[a-f0-9]{64}', config_digest):
                raise BuildError('配置摘要无效')
            blob = client.get(url + '/blobs/' + config_digest).raise_for_status()
            _digest(blob, config_digest)
            image = blob.json()
            config = image['config']
            labels = config.get('Labels') or {}
            if (image['os'] != 'linux' or image['architecture'] != 'amd64' or
                    config.get('Entrypoint') != [ENTRY] or config.get('WorkingDir') != '/workspace' or
                    not re.fullmatch('sha256:[a-f0-9]{64}', labels.get('org.opencontainers.image.base.digest', '')) or
                    labels.get('mini-paas.fingerprint') != fingerprint or
                    labels.get('mini-paas.ssh') != str(ssh).lower()):
                raise BuildError('镜像元数据或运行契约不匹配，禁止覆盖')
            return digest
    except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError, RegistryError) as exc:
        if isinstance(exc, BuildError):
            raise
        raise BuildError('私有 Registry 不可用或镜像验证失败') from exc
