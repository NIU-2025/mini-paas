"""BuildKit context and namespaced, deterministic one-shot Jobs."""
from app.services.system_logs import observe as observe_event
import json
from pathlib import Path
from shlex import quote

from kubernetes import client
from kubernetes.client.exceptions import ApiException

from app.core.config import settings
from app.services.image_build_registry import BuildError, ENTRY, pod_registry_endpoint
from app.services.namespace_service import make_clients
from app.services.monitoring.log_sanitizer import redact

ASSETS = Path(__file__).with_name('build_assets')
TIMEOUT = (3, 10)
REGISTRY_CHECK = 'registry-check'


class RegistryCheckError(BuildError):
    """A safe diagnostic from the init container, before the worker has logs."""


def registry_check(url):
    # Use the Pod resolver and egress policy. Do not pass the registry Secret to this container.
    script = """result=$(curl -q --noproxy '*' --silent --show-error --connect-timeout 4 --max-time 10 \
    --max-filesize 65536 --output /dev/null --write-out '%{http_code}:%{content_type}' "$CHECK_URL") || exit $?
echo "Registry /v2/ HTTP ${result%%:*}"
case "$result" in
    200:text/html*) exit 22 ;;
    200:*) exit 0 ;;
    401:*) [ "$HAS_AUTH" = yes ] && exit 0; exit 100 ;;
    403:*) exit 100 ;;
    *) exit 22 ;;
esac"""
    return {
        'name': REGISTRY_CHECK, 'image': settings.build_registry_check_image,
        'command': ['/bin/sh', '-ec'], 'args': [script],
        'env': [{'name': 'CHECK_URL', 'value': url},
                {'name': 'HAS_AUTH', 'value': 'yes' if settings.build_registry_secret else 'no'}],
        'securityContext': {'runAsNonRoot': True, 'runAsUser': 1000, 'runAsGroup': 1000,
                            'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True,
                            'capabilities': {'drop': ['ALL']}, 'seccompProfile': {'type': 'RuntimeDefault'}},
        'resources': {'requests': {'cpu': '10m', 'memory': '16Mi', 'ephemeral-storage': '1Mi'},
                      'limits': {'cpu': '100m', 'memory': '64Mi', 'ephemeral-storage': '16Mi'}},
    }


def check_registry_status(status):
    # Never try reading the worker log on an init failure. Kubernetes has not started it.
    for init in status.init_container_statuses or []:
        if init.name != REGISTRY_CHECK:
            continue
        state = init.state
        if not state:
            continue
        if state.waiting and state.waiting.reason in ('ImagePullBackOff', 'InvalidImageName'):
            raise RegistryCheckError('无法下载仓库检查工具，请检查构建节点的镜像下载服务。尚未开始构建。')
        if not state.terminated or state.terminated.exit_code == 0:
            continue
        reason = {
            6: '无法解析私有镜像仓库的主机名，请检查仓库地址和域名解析。',
            7: '无法连接私有镜像仓库，请检查仓库地址和端口。',
            28: '连接私有镜像仓库超时，请检查构建节点的网络和出站规则。',
            22: '私有镜像仓库响应异常，请检查仓库地址和服务状态。',
            35: '无法与私有镜像仓库建立安全连接，请检查仓库协议。',
            60: '私有镜像仓库的证书验证失败，请检查证书和仓库主机名。',
            100: '私有镜像仓库拒绝访问，请检查仓库登录配置和权限。',
        }.get(state.terminated.exit_code, '私有镜像仓库连接检查失败，请检查仓库配置和网络。')
        raise RegistryCheckError(reason + '尚未开始构建。')


def render(r):
    files = {'entrypoint.sh': (ASSETS / 'entrypoint.sh').read_text(encoding='utf8')}
    lines = []
    if r.get('python'):
        lines.append('FROM ' + r['uv_ref'] + ' AS uv')
    if r.get('node'):
        lines.append('FROM ' + r['node_ref'] + ' AS node')
    lines += ['FROM ' + r['base_ref'], 'USER root', 'WORKDIR /tmp']
    packages = ' '.join(map(quote, r['packages']))
    if r['distro'].startswith('alpine'):
        lines.append('RUN apk add --no-cache ' + packages)
    else:
        files['install.sh'] = apt_script(r, packages)
        lines += ['COPY install.sh /tmp/mp-install', 'RUN sh /tmp/mp-install && rm /tmp/mp-install']
    if r.get('python'):
        lines += ['COPY --from=uv /uv /usr/local/bin/uv', 'ENV UV_PYTHON_INSTALL_DIR=/opt/python',
                  f"RUN uv python install {r['python']} && uv venv --python {r['python']} /opt/venv && chmod -R a+rX /opt/python",
                  'ENV VIRTUAL_ENV=/opt/venv PATH="/opt/venv/bin:$PATH"']
        if r['requirements']:
            files['requirements.txt'] = r['requirements']
            lines += ['COPY requirements.txt /tmp/requirements.txt',
                      'RUN uv pip install --no-deps --require-hashes --only-binary :all: --index-url ' +
                      quote(r['pip_source']) + ' -r /tmp/requirements.txt']
    if r.get('node'):
        lines += ['COPY --from=node /usr/local/ /usr/local/', 'RUN node --version && npm --version']
        if r['npm_lock']:
            files['package.json'] = json.dumps(r['npm_manifest'], sort_keys=True)
            files['package-lock.json'] = r['npm_lock']
            lines += ['COPY package.json package-lock.json /opt/npm/',
                      'RUN cd /opt/npm && npm ci --ignore-scripts --no-audit --no-fund --registry=' + quote(r['npm_source']),
                      'ENV NODE_PATH=/opt/npm/node_modules PATH="/opt/npm/node_modules/.bin:$PATH"']
    for i, step in enumerate(r['steps']):
        # Never interpolate a shell body into Dockerfile syntax.
        files[f'step-{i}'] = step['run'] + '\n'
        lines += [f'COPY step-{i} /tmp/mp-step',
                  f"RUN timeout -k 10 {step['timeout_seconds']} {step['shell']} -e /tmp/mp-step && rm /tmp/mp-step"]
    lines += ['RUN set -eu; if getent passwd 1000 >/dev/null; then userdel "$(getent passwd 1000 | cut -d: -f1)"; fi; '
              'if getent group 1000 >/dev/null; then groupdel "$(getent group 1000 | cut -d: -f1)"; fi; '
              'groupadd -g 1000 developer; useradd -m -u 1000 -g 1000 -s /bin/bash developer; '
              'mkdir -p /workspace /run/sshd; chown developer:developer /workspace; rm -f /etc/ssh/ssh_host_*',
              'COPY entrypoint.sh ' + ENTRY,
              f'RUN chmod 755 {ENTRY} && sh -n {ENTRY} && runuser -u developer -- bash -c "test -w /workspace"']
    if r['ssh']:
        files['sshd_config'] = (ASSETS / 'sshd_config').read_text(encoding='utf8')
        lines += ['COPY sshd_config /etc/ssh/sshd_config',
                  'RUN ssh-keygen -q -t ed25519 -N "" -f /tmp/check_key && '
                  '/usr/sbin/sshd -t -h /tmp/check_key && rm -f /tmp/check_key*', 'EXPOSE 22']
    # Custom steps must not silently replace the packages shown for approval.
    checks = ['set -eu']
    for pin in r['packages']:
        package, version = pin.split('=', 1)
        if r['distro'].startswith('alpine'):
            checks.append('apk info -e ' + quote(package + '=' + version))
        else:
            query = "dpkg-query -W -f='${Version}' " + quote(package)
            checks.append(f'test "$({query})" = {quote(version)}')
    files['verify.sh'] = '\n'.join(checks) + '\n'
    lines += ['COPY verify.sh /tmp/mp-verify', 'RUN sh /tmp/mp-verify && rm /tmp/mp-verify']
    if r.get('python'):
        lines.append('RUN python -V && uv pip check')
        lines.append("RUN echo 'export PATH=/opt/venv/bin:$PATH' > /etc/profile.d/mini-paas-python.sh")
    if r.get('npm_lock'):
        lines.append("RUN echo 'export NODE_PATH=/opt/npm/node_modules PATH=/opt/npm/node_modules/.bin:$PATH' > /etc/profile.d/mini-paas-node.sh")
    if r.get('node'):
        lines.append('RUN node --version && npm --version')
    lines += ['WORKDIR /workspace', f'ENTRYPOINT ["{ENTRY}"]',
              'LABEL mini-paas.fingerprint="__FINGERPRINT__" mini-paas.ssh="' + str(r['ssh']).lower() +
              '" org.opencontainers.image.base.digest="' + r['base_ref'].split('@')[1] + '"']
    files['Dockerfile'] = '\n'.join(lines) + '\n'
    return files


def apt_script(r, packages):
    # Try only configured mirrors. apt verifies the signed release and package checksums.
    mirrors = ' '.join(map(quote, r.get('apt_sources', [])))
    install = 'apt-get -o APT::Update::Error-Mode=any update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ' + packages
    if not mirrors:
        return 'set -e\n' + install + ' && rm -rf /var/lib/apt/lists/*\n'
    return f"""set -eu
rm -f /etc/apt/sources.list.d/ubuntu.sources
for mirror in {mirrors}; do
  echo "deb $mirror {r['distro']} main universe" > /etc/apt/sources.list
  echo "deb $mirror {r['distro']}-updates main universe" >> /etc/apt/sources.list
  echo "deb $mirror {r['distro']}-security main universe" >> /etc/apt/sources.list
  if {install}; then rm -rf /var/lib/apt/lists/*; exit 0; fi
done
exit 1
"""


def name(task, scan=False):
    return f"mp-{'scan' if scan else 'build'}-{task.id}-{task.attempt_count}"


def labels(task):
    return {'app': 'mini-paas-builder', 'mini-paas.io/task': str(task.id),
            'mini-paas.io/attempt': str(task.attempt_count)}


def manifest(task, scan=False, cache_from=None):
    job = name(task, scan)
    registry_url, aliases = pod_registry_endpoint()

    def pod_ref(ref):
        # Only normalize the aliased host. Preserve the approved repository, tag and digest.
        authority, _, path = ref.partition('/')
        if aliases and authority.lower() == settings.registry_image_prefix.lower():
            return authority.lower() + '/' + path
        return ref

    meta = {'name': job, 'labels': labels(task), 'annotations': {'mini-paas.io/fingerprint': task.build_fingerprint}}
    mounts, volumes, env = [], [], {}
    if settings.build_registry_secret:
        mounts.append({'name': 'auth', 'mountPath': '/auth', 'readOnly': True})
        volumes.append({'name': 'auth', 'secret': {
            'secretName': settings.build_registry_secret,
            'items': [{'key': '.dockerconfigjson', 'path': 'config.json'}],
        }})
        env['DOCKER_CONFIG'] = '/auth'
    security = {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}}
    if scan:
        image = settings.build_scanner
        command = ['trivy']
        template = 'SCAN_START\n{{range .}}{{range .Vulnerabilities}}{{.Severity}} {{.VulnerabilityID}} {{.PkgName}} {{.InstalledVersion}} {{.FixedVersion}}\n{{end}}{{end}}SCAN_END'
        args = ['image', '--quiet', '--no-progress', '--image-src', 'remote', '--scanners', 'vuln',
                '--severity', 'HIGH,CRITICAL', '--format', 'template', '--template', template,
                pod_ref(task.target_image_ref).rsplit(':', 1)[0] + '@' + task.image_digest]
        if settings.registry_api_url.startswith('http://'):
            env['TRIVY_INSECURE'] = 'true'
        env['TRIVY_CACHE_DIR'] = '/tmp/trivy'
    else:
        image = task.resolved_spec['builder']
        volumes += [{'name': 'context', 'configMap': {'name': job}},
                    {'name': 'config', 'configMap': {'name': 'buildkit-config'}}]
        mounts += [{'name': k, 'mountPath': '/' + k, 'readOnly': True} for k in ('context', 'config')]
        # The image's default subids start at 100000, outside a normal Pod user namespace.
        # Keep these mounts mandatory and local to the builder, never the scanner.
        mounts += [{'name': 'config', 'subPath': 'subids', 'mountPath': path, 'readOnly': True}
                   for path in ('/etc/subuid', '/etc/subgid')]
        # Unmasked proc inside the Pod user namespace lets runc mount a private /proc for RUN.
        security.update(runAsUser=1000, runAsGroup=1000, runAsNonRoot=True, privileged=False,
                        procMount='Unmasked',
                        allowPrivilegeEscalation=True, capabilities={'drop': ['ALL'], 'add': ['SETUID', 'SETGID']},
                        seccompProfile={'type': 'Unconfined'}, appArmorProfile={'type': 'Unconfined'})
        env['BUILDKITD_FLAGS'] = '--config=/config/buildkitd.toml --oci-worker-snapshotter=native'
        env['TARGET'] = pod_ref(task.target_image_ref)
        command = ['/bin/sh', '-ec']
        args = ['mkdir /tmp/context; cp -L /context/* /tmp/context/; '
                'exec buildctl-daemonless.sh build --progress=plain --frontend=dockerfile.v0 '
                '--local context=/tmp/context --local dockerfile=/tmp/context --opt platform=linux/amd64 '
                '--output "type=image,name=$TARGET,push=true,oci-mediatypes=true" --export-cache type=inline']
        if cache_from:
            env['CACHE_FROM'] = pod_ref(cache_from)
            args[0] += ' --import-cache "type=registry,ref=$CACHE_FROM"'
    container = {'name': 'worker', 'image': image, 'command': command, 'args': args,
                 'env': [{'name': k, 'value': v} for k, v in env.items()],
                 'securityContext': security, 'volumeMounts': mounts,
                 'resources': {'requests': {'cpu': '250m', 'memory': '512Mi', 'ephemeral-storage': '1Gi'},
                               'limits': {'cpu': settings.build_cpu, 'memory': settings.build_memory,
                                          'ephemeral-storage': settings.build_storage}}}
    pod = {'restartPolicy': 'Never', 'serviceAccountName': 'image-builder', 'automountServiceAccountToken': False,
           'nodeSelector': {'mini-paas.io/build-node': 'true', 'kubernetes.io/arch': 'amd64'},
           'containers': [container], 'volumes': volumes}
    if aliases:
        pod['hostAliases'] = aliases
    if not scan:
        pod['hostUsers'] = False
        pod['initContainers'] = [registry_check(registry_url)]
    return {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': meta,
            'spec': {'backoffLimit': 0, 'activeDeadlineSeconds': settings.build_timeout_seconds,
                     'template': {'metadata': {'labels': labels(task)}, 'spec': pod}}}


def assert_owned(obj, task):
    if (any((obj.metadata.labels or {}).get(k) != v for k, v in labels(task).items()) or
            (obj.metadata.annotations or {}).get('mini-paas.io/fingerprint') != task.build_fingerprint):
        raise BuildError('同名构建资源归属异常，已停止操作')


class Executor:
    def __init__(self):
        self.core, _ = make_clients()
        self.batch = client.BatchV1Api()
        self.ns = settings.build_namespace

    def read(self, task, scan=False, context=False):
        lookup = self.core.read_namespaced_config_map if context else self.batch.read_namespaced_job
        try:
            obj = lookup(name(task, scan), self.ns, _request_timeout=TIMEOUT)
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise
        assert_owned(obj, task)
        return obj

    @observe_event('build', 'kubernetes', success='submitted')
    def ensure(self, task, scan=False, cache_from=None):
        job = self.read(task, scan)
        if job:
            return job
        body = manifest(task, scan, cache_from)
        if not scan:
            files = render(task.resolved_spec)
            files['Dockerfile'] = files['Dockerfile'].replace('__FINGERPRINT__', task.build_fingerprint)
            if files['Dockerfile'] != task.resolved_spec['dockerfile']:
                raise BuildError('构建器版本已变化，请重新预览')
            context = self.read(task, context=True)
            if context and context.data != files:
                raise BuildError('构建上下文与审批不符')
            if not context:
                self.core.create_namespaced_config_map(self.ns, {'metadata': body['metadata'], 'immutable': True,
                                                        'data': files}, _request_timeout=TIMEOUT)
        return self.batch.create_namespaced_job(self.ns, body, _request_timeout=TIMEOUT)

    def logs(self, job, scan=False, limit=12000):
        pods = self.core.list_namespaced_pod(self.ns, label_selector='job-name=' + job.metadata.name,
                                            _request_timeout=TIMEOUT)
        for pod in pods.items:
            if not any(o.uid == job.metadata.uid for o in pod.metadata.owner_references or []):
                continue
            if not scan:
                check_registry_status(pod.status)
            if pod.status.phase == 'Pending':
                return ''
            limit = 131072 if scan else min(limit, 262144)
            raw = self.core.read_namespaced_pod_log(pod.metadata.name, self.ns, container='worker',
                                                      limit_bytes=limit, _request_timeout=TIMEOUT)
            if settings.registry_password:
                raw = raw.replace(settings.registry_password, '[REDACTED]')
            return redact(raw, limit)
        return ''

    @observe_event('build', 'kubernetes', success='submitted')
    def cleanup(self, task):
        for scan, context in [(True, False), (False, False), (False, True)]:
            obj = self.read(task, scan, context)
            if obj:
                delete = self.core.delete_namespaced_config_map if context else self.batch.delete_namespaced_job
                delete(obj.metadata.name, self.ns, body={'propagationPolicy': 'Foreground',
                       'preconditions': {'uid': obj.metadata.uid}}, _request_timeout=TIMEOUT)
                return False
        return True
