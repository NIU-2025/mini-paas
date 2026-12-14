"""Resolve trusted metadata only. No Dockerfile, user commands or package scripts run here."""
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from app.core.config import settings
from app.services.image_build_registry import BuildError, sources, upstream

BASES = {
    'ubuntu': ('library/ubuntu', {'24.04': 'noble', '22.04': 'jammy'}),
    'debian': ('library/debian', {'12-slim': 'bookworm', '12': 'bookworm'}),
    'python': ('library/python', {'3.11-slim-bookworm': 'bookworm', '3.12-slim-bookworm': 'bookworm'}),
    'alpine': ('library/alpine', {'3.21': 'alpine321'}),
    'cuda': ('nvidia/cuda', {'12.4.1-runtime-ubuntu22.04': 'jammy'}),
}


def capabilities():
    return {'enabled': settings.image_build_enabled, 'bases': {n: list(tags) for n, (_, tags) in BASES.items()},
            'catalogs': [p.stem for p in Path(settings.build_catalog_dir).glob('*.gz')],
            'python': settings.build_python_version, 'node': settings.build_node_version,
            'platform': 'linux/amd64', 'custom_steps': 8, 'timeout': settings.build_timeout_seconds,
            'limits': {'cpu': settings.build_cpu, 'memory': settings.build_memory, 'disk': settings.build_storage},
            'scan_policy': 'block_critical' if settings.build_block_critical else 'report'}


def system_lock(spec, distro, python):
    # Open the projected file for each new plan so catalog refreshes need no API restart.
    path = Path(settings.build_catalog_dir) / (distro + '.gz')
    try:
        with gzip.open(path, 'rt', encoding='utf8') as source:
            versions = dict(line.split() for line in source if line.strip())
    except (OSError, ValueError) as exc:
        raise BuildError(f'缺少或无法读取 {distro} 的受信软件包索引，请刷新构建目录') from exc
    required = ['bash', 'ca-certificates', 'coreutils']
    if distro.startswith('alpine'):
        required += ['shadow', 'util-linux', 'runuser', 'libstdc++']
    else:
        required += ['passwd', 'util-linux', 'libstdc++6']
    if spec.features.ssh:
        required.append('openssh-server')
    packages = {}
    for request in required + spec.system_packages:
        name, _, pin = request.partition('=')
        if python and name in ('python3', 'python' + python, 'python' + '.'.join(python.split('.')[:2])) and not pin:
            continue
        version = versions.get(name)
        if not version or not re.fullmatch(r'[A-Za-z0-9.+:~_-]+', version) or (pin and version != pin):
            raise BuildError(f'{distro} 软件包索引中没有 {request}，请检查版本或刷新索引')
        packages[name] = version
    return [name + '=' + version for name, version in sorted(packages.items())]


def run_resolver(directory, args):
    env = {'PATH': '/usr/local/bin:' + os.defpath, 'HOME': directory,
           'GIT_TERMINAL_PROMPT': '0', 'UV_NO_PROGRESS': '1', 'UV_HTTP_RETRIES': '0', 'npm_config_cache': directory + '/cache'}
    return subprocess.run(args, cwd=directory, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, check=True, timeout=35).stdout


def python_lock(packages, version, alpine):
    with TemporaryDirectory() as tmp:
        try:
            listing = run_resolver(tmp, ['uv', 'python', 'list', '--only-downloads', '--all-versions',
                                         '--output-format', 'json', '--all-platforms', '--offline'])
            versions = [r['version'] for r in json.loads(listing) if r['key'] == 'cpython-' + r['version'] + '-linux-x86_64-' + ('musl' if alpine else 'gnu')
                        and re.fullmatch(r'\d+\.\d+\.\d+', r['version'])
                        and r['version'].split('.')[:len(version.split('.'))] == version.split('.')]
            exact = max(versions, key=lambda v: tuple(map(int, v.split('.'))))
        except (OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
            raise BuildError('Python 版本不可用，请检查 uv 解析器及运行时版本') from exc
        names = sorted(p.name.lower() + ('==' + p.version if p.version else '') for p in packages)
        if not any(p.name.lower() == 'pip' for p in packages):
            names.append('pip')
        Path(tmp, 'requirements.in').write_text('\n'.join(names), encoding='utf8')
        for url in sources(settings.build_pip_sources):
            try:
                lock = run_resolver(tmp, ['uv', 'pip', 'compile', '--no-config', '--no-build',
                    '--no-python-downloads', '--no-header', '--no-annotate', '--generate-hashes',
                    '--python-version', exact, '--python-platform', 'x86_64-unknown-linux-' + ('musl' if alpine else 'gnu'),
                    '--index-url', url, 'requirements.in'])
                if lock.strip() and '--hash=sha256:' in lock and '://' not in lock:
                    return exact, lock, url
            except (OSError, subprocess.SubprocessError):
                continue
    raise BuildError('Python 依赖解析失败，请检查版本、二进制包和可信 PyPI 源')


def node_lock(packages, version, alpine):
    tag = version + ('-alpine3.21' if alpine else '-bookworm-slim')
    image = upstream('library/node', tag)
    if not packages:
        return image, {}, '', ''
    manifest = {'name': 'workload', 'version': '1.0.0', 'private': True,
                'dependencies': {p.name: p.version or 'latest' for p in sorted(packages, key=lambda p: p.name)}}
    for url in sources(settings.build_npm_sources):
        with TemporaryDirectory() as tmp:
            Path(tmp, 'package.json').write_text(json.dumps(manifest), encoding='utf8')
            try:
                run_resolver(tmp, ['npm', 'install', '--package-lock-only', '--ignore-scripts', '--no-audit',
                                   '--no-fund', '--fetch-retries=0', '--git=/bin/false', '--registry=' + url])
                lock = json.loads(Path(tmp, 'package-lock.json').read_text(encoding='utf8'))
                for key, row in lock['packages'].items():
                    if key and (not row.get('integrity') or not row.get('resolved', '').startswith(url + '/')):
                        raise BuildError('npm 依赖缺少校验信息或包含非授权来源')
                return image, manifest, json.dumps(lock, sort_keys=True), url
            except (OSError, subprocess.SubprocessError, KeyError, ValueError):
                continue
    raise BuildError('npm 依赖解析失败，请检查版本和可信 npm 源')


def resolve(spec):
    if sum(s.timeout_seconds for s in spec.custom_steps) > settings.build_timeout_seconds:
        raise BuildError('自定义步骤总时长超过构建限制')
    repo, tags = BASES[spec.base_image.name]
    tag = spec.base_image.version or next(iter(tags))
    if tag not in tags:
        raise BuildError('当前平台不支持此基础镜像版本')
    distro = tags[tag]
    alpine = distro.startswith('alpine')
    runtimes = {r.name: r.version for r in spec.runtimes}
    if spec.python_packages or spec.base_image.name == 'python':
        runtimes.setdefault('python', None)
    if spec.base_image.name == 'python':
        runtimes['python'] = runtimes['python'] or tag[:4]
    if spec.npm_packages:
        runtimes.setdefault('node', None)
    if spec.base_image.name == 'python' and '.'.join(runtimes['python'].split('.')[:2]) != tag[:4]:
        raise BuildError('Python 运行时必须与 Python 基础镜像版本一致')
    if 'python' in runtimes:
        runtimes['python'] = runtimes['python'] or settings.build_python_version
    result = {'base': spec.base_image.name + ':' + tag, 'platform': spec.target_platform, 'distro': distro,
              'packages': system_lock(spec, distro, runtimes.get('python')),
              'apt_sources': list(sources(settings.build_apt_sources)) if distro in ('noble', 'jammy') else [],
              'ssh': spec.features.ssh, 'steps': [s.model_dump() for s in spec.custom_steps],
              'builder': settings.build_image, 'generator': '1', 'base_ref': upstream(repo, tag)}
    if 'python' in runtimes:
        if not re.fullmatch(r'3\.(10|11|12|13)(\.\d+)?', runtimes['python']):
            raise BuildError('目前支持 Python 3.10 至 3.13')
        result['python'], result['requirements'], result['pip_source'] = python_lock(
            spec.python_packages, runtimes['python'], alpine)
        result['uv_ref'] = upstream('astral-sh/uv', settings.build_uv_version, uv=True)
    if 'node' in runtimes:
        version = runtimes['node'] or settings.build_node_version
        if not re.fullmatch(r'(20|22|24)(\.\d+\.\d+)?', version):
            raise BuildError('目前支持 Node.js 20、22、24，可指定完整版本')
        result['node'] = version
        result['node_ref'], result['npm_manifest'], result['npm_lock'], result['npm_source'] = node_lock(
            spec.npm_packages, version, alpine)
    return result
