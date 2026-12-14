"""Read image sizes from manifests only. Never fetch an image layer or arbitrary host."""
import asyncio
import re
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.services.image_build_registry import ACCEPT, _digest

HUB = 'https://registry-1.docker.io'
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
REPOSITORY = re.compile(r'[a-z0-9]+(?:(?:[._/]|__|-+)[a-z0-9]+)*')


def _target(ref):
    path, _, digest = ref.partition('@')
    if '@' in ref and not DIGEST.fullmatch(digest):
        return None
    repo, sep, tag = path.rpartition(':')
    if not sep or '/' in tag:
        repo, tag = path, 'latest'
    if not re.fullmatch(r'[\w][\w.-]{0,127}', tag, re.ASCII):
        return None
    host, slash, suffix = repo.partition('/')
    if slash and host.lower() == settings.registry_image_prefix.lower():
        origin = urlsplit(settings.registry_api_url)
        if (origin.scheme not in ('http', 'https') or not origin.hostname or origin.username is not None
                or origin.query or origin.fragment or origin.path not in ('', '/')
                or not suffix.startswith(settings.registry_repository_prefix)):
            return None
        repo, base, private = suffix, settings.registry_api_url.rstrip('/'), True
    else:
        # Short names such as nginx:latest are official Docker Hub images.
        if slash and host.lower() in ('docker.io', 'index.docker.io', 'registry-1.docker.io'):
            repo = suffix
        elif slash and ('.' in host or ':' in host or host == 'localhost'):
            return None
        if '/' not in repo:
            repo = 'library/' + repo
        base, private = HUB, False
    if REPOSITORY.fullmatch(repo):
        return base, repo, digest or tag, private


def _manifest_size(manifest):
    layers = manifest.get('layers')
    if manifest.get('schemaVersion') != 2 or not isinstance(layers, list):
        return None
    total = 0
    for descriptor in [manifest.get('config'), *layers]:
        size = descriptor.get('size') if isinstance(descriptor, dict) else None
        if type(size) is not int or size < 0:
            return None
        total += size
    return total


async def _read_size(client, ref):
    target = _target(ref)
    if target is None:
        return None
    base, repo, version, private = target
    headers = {'Accept': ACCEPT}
    auth = None
    if private:
        if settings.registry_username:
            auth = (settings.registry_username, settings.registry_password)
    else:
        response = await client.get('https://auth.docker.io/token', params={
            'service': 'registry.docker.io', 'scope': f'repository:{repo}:pull'})
        token = response.raise_for_status().json()['token']
        headers['Authorization'] = 'Bearer ' + token
    url = f'{base}/v2/{repo}/manifests/'
    # An index's descriptor size measures only the child JSON. Read the amd64 manifest.
    for _ in range(2):
        response = await client.get(url + version, headers=headers, auth=auth)
        response.raise_for_status()
        _digest(response, version if DIGEST.fullmatch(version) else None)
        data = response.json()
        if not isinstance(data, dict):
            return None
        if 'manifests' not in data:
            return _manifest_size(data)
        version = next((entry.get('digest') for entry in data['manifests']
                        if entry.get('platform', {}).get('os') == 'linux'
                        and entry['platform'].get('architecture') == 'amd64'), None)
        if not version or not DIGEST.fullmatch(version):
            return None
    return None


async def image_sizes(refs):
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5,
                                 limits=httpx.Limits(max_connections=4)) as client:
        async def lookup(ref):
            try:
                async with asyncio.timeout(10):
                    return await _read_size(client, ref)
            except (httpx.HTTPError, TimeoutError, KeyError, TypeError, ValueError, AttributeError):
                return None

        unique = list(dict.fromkeys(refs))
        sizes = await asyncio.gather(*(lookup(ref) for ref in unique))
        return dict(zip(unique, sizes))
