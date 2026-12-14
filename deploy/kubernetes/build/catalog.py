"""Optional Docker fallback for administrators without in-cluster package access."""
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
from app.services.package_catalog_sync import encode_catalog, normalize

IMAGES = {'noble': 'ubuntu:24.04', 'jammy': 'ubuntu:22.04', 'bookworm': 'debian:12-slim',
          'alpine321': 'alpine:3.21'}
# Never accept an arbitrary image, command or package from a build request.
APT = """apt-get -o APT::Update::Error-Mode=any update >&2
apt-cache dumpavail | awk '/^Package: / {p=$2} /^Version: / {print p, $2}'"""
# Let APK select the newest version per name before the shared strict validation.
APK = r"""apk update >&2
apk search '*' | sed -E 's/^(.+)-([0-9][^-]*-r[0-9]+)$/\1 \2/'"""
items = []
for distro in sys.argv[1:] or IMAGES:
    shell, script = ('sh', APK) if distro.startswith('alpine') else ('bash', APT)
    output = subprocess.check_output(['docker', 'run', '--rm', '--platform', 'linux/amd64', '--pull=always',
                                      IMAGES[distro], shell, '-o', 'pipefail', '-ec', script])
    items.append({'apiVersion': 'v1', 'kind': 'ConfigMap',
                  'metadata': {'name': 'build-' + distro, 'namespace': 'niu-service'},
                  'binaryData': {distro + '.gz': encode_catalog(normalize(output))}})
print(json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': items}))
