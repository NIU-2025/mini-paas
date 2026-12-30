"""Publish signed distribution package lists without loading API or database settings."""
from app.services.system_logs import observe as observe_event
import base64
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys


DISTROS = ('noble', 'jammy', 'bookworm', 'alpine321')
MAX_RAW = 16 * 1024 * 1024
TIMEOUT = (5, 30)


def normalize(raw: bytes) -> bytes:
    if len(raw) > MAX_RAW:
        raise ValueError('package list too large')
    packages = {}
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) != 2 or not line.isascii() or b'=' in line:
            raise ValueError('invalid package row')
        name, version = fields
        if packages.setdefault(name, version) != version:
            raise ValueError('conflicting versions for a package')
    if len(packages) < 1000 or not {b'bash', b'ca-certificates', b'coreutils'} <= packages.keys():
        raise ValueError('incomplete package list')
    return b''.join(name + b' ' + version + b'\n' for name, version in sorted(packages.items()))


def encode_catalog(data: bytes) -> str:
    payload = gzip.compress(data, mtime=0)
    if len(payload) > 1_000_000:
        raise ValueError('compressed catalog exceeds ConfigMap budget')
    return base64.b64encode(payload).decode('ascii')


@observe_event('catalog', None, success='completed')
def sync_one(api, namespace, distro, directory):
    name, key = 'build-' + distro, distro + '.gz'
    with (directory / distro).open('rb') as source:
        data = normalize(source.read(MAX_RAW + 1))
    count = data.count(b'\n')
    digest = sha256(data).hexdigest()
    current = api.read_namespaced_config_map(name, namespace, _request_timeout=TIMEOUT)
    previous = (current.binary_data or {}).get(key)
    if previous:
        # Compare actual content, including legacy maps without a checksum annotation.
        with gzip.GzipFile(fileobj=BytesIO(base64.b64decode(previous, validate=True))) as source:
            old = normalize(source.read(MAX_RAW + 1))
        if sha256(old).hexdigest() == digest:
            print(f'{distro}: unchanged ({count} packages)')
            return
        if count * 5 < old.count(b'\n') * 4:
            raise ValueError('package count dropped by more than 20%')
    body = {
        'metadata': {'resourceVersion': current.metadata.resource_version,
                     'annotations': {'mini-paas.io/catalog-sha256': digest}},
        'binaryData': {key: encode_catalog(data)},
    }
    api.patch_namespaced_config_map(name, namespace, body, _content_type='application/merge-patch+json',
                                    _request_timeout=TIMEOUT)
    action = 'updated' if previous else 'initialized'
    print(f'{distro}: {action} ({count} packages, sha256={digest})')


@observe_event('catalog', None, success='completed')
def sync_all(api, namespace, directory):
    failed = False
    for distro in DISTROS:
        try:
            sync_one(api, namespace, distro, directory)
        except Exception as exc:
            # A failed distribution must not prevent the other valid updates.
            failed = True
            reason = str(exc) if isinstance(exc, (ValueError, OSError)) else type(exc).__name__
            if getattr(exc, 'status', None):
                reason = f'Kubernetes API HTTP {exc.status}'
            print(f'{distro}: failed ({reason}), check fetch-{distro} and ConfigMap build-{distro}',
                  file=sys.stderr)
    return int(failed)


if __name__ == '__main__':
    from kubernetes import client, config

    config.load_incluster_config()
    namespace = Path('/var/run/secrets/kubernetes.io/serviceaccount/namespace').read_text().strip()
    with client.ApiClient() as api_client:
        sys.exit(sync_all(client.CoreV1Api(api_client), namespace, Path('/catalog')))
