"""Read the configured Registry V2 catalog without downloading images."""
import re
from urllib.parse import urljoin, urlsplit

import httpx


class RegistryError(Exception):
    pass


def list_registry_images(client, api_url, image_prefix, repository_prefix):
    base = api_url.rstrip('/')
    origin = urlsplit(base)
    if origin.scheme not in ('http', 'https') or not origin.netloc or origin.path not in ('', '/'):
        raise RegistryError('invalid registry URL')
    url = base + '/v2/_catalog'
    seen = set()
    repositories = set()
    try:
        while url:
            if url in seen or len(seen) >= 1000:
                raise RegistryError('invalid pagination')
            seen.add(url)
            response = client.get(url)
            response.raise_for_status()
            data = response.json()
            entries = data['repositories']
            if not isinstance(entries, list) or any(not isinstance(item, str) for item in entries):
                raise RegistryError('invalid catalog')
            repositories.update(entries)
            next_url = response.links.get('next', {}).get('url')
            url = urljoin(url, next_url) if next_url else None
            if url:
                target = urlsplit(url)
                if (target.scheme, target.netloc, target.path) != (origin.scheme, origin.netloc, '/v2/_catalog'):
                    raise RegistryError('invalid pagination target')
        result = []
        for repo in sorted(repositories):
            if not repo.startswith(repository_prefix) or not re.fullmatch(r'[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)+', repo):
                continue
            response = client.get(f'{base}/v2/{repo}/tags/list')
            response.raise_for_status()
            data = response.json()
            tags = data.get('tags') or []
            if data.get('name') != repo or not isinstance(tags, list):
                raise RegistryError('invalid tags')
            for tag in tags:
                if not isinstance(tag, str) or not re.fullmatch(r'[\w][\w.-]{0,127}', tag, re.ASCII):
                    raise RegistryError('invalid tag')
                result.append({'repository': repo, 'tag': tag, 'image_ref': f'{image_prefix}/{repo}:{tag}'})
        return result
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
        raise RegistryError('registry unavailable or invalid response') from error
