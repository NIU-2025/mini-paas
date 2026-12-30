"""Bounded, isolated connectivity probes for scheduled jobs."""
import math
import os
from pathlib import Path
import subprocess
import sys
import time

from app.core.config import settings

LABEL = {'mysql': 'MySQL', 'kubernetes': 'Kubernetes API', 'postgres': 'PostgreSQL'}


def check(name, timeout):
    seconds = max(1, math.ceil(timeout))
    if name == 'mysql':
        import pymysql
        connection = pymysql.connect(host=settings.db_host, port=settings.db_port, user=settings.db_user,
            password=settings.db_password, database=settings.db_name, connect_timeout=seconds,
            read_timeout=seconds, write_timeout=seconds)
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
                cursor.fetchone()
        finally:
            connection.close()
    elif name == 'postgres':
        import psycopg
        if not settings.checkpoint_db_password:
            raise ValueError('missing configuration')
        with psycopg.connect(host=settings.checkpoint_db_host, port=settings.checkpoint_db_port,
                dbname=settings.checkpoint_db_name, user=settings.checkpoint_db_user,
                password=settings.checkpoint_db_password, connect_timeout=seconds,
                options=f'-c statement_timeout={int(timeout * 1000)}') as connection:
            connection.execute('SELECT 1').fetchone()
    elif name == 'kubernetes':
        from app.services.namespace_service import make_clients
        namespace_path = Path('/var/run/secrets/kubernetes.io/serviceaccount/namespace')
        namespace = os.environ.get('POD_NAMESPACE') or (namespace_path.read_text().strip() if namespace_path.exists() else 'niu-service')
        core, _ = make_clients()
        try:
            core.list_namespaced_pod(namespace, limit=1, _request_timeout=timeout)
        finally:
            core.api_client.close()
    else:
        raise ValueError('invalid dependency')


def _probe(name, timeout):
    # 独立进程让即使卡住的 DNS 解析器也遵守剩余截止时间.
    result = subprocess.run([sys.executable, '-m', 'app.dependency_wait', '--check', name, str(timeout)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                            timeout=timeout, check=False)
    return result.returncode == 0, result.stdout.strip()


def wait_for(names, *, budget=120, interval=5, probe=_probe, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + budget
    remaining = set(names)
    errors = {}
    last_success = set()
    checked = set()
    while True:
        remaining = set(names)
        checked = set()
        for name in names:
            left = deadline - clock()
            if left <= 0:
                break
            print(f'正在等待 {LABEL[name]}', flush=True)
            checked.add(name)
            limit = settings.dependency_kubernetes_probe_timeout_seconds if name == 'kubernetes' else 10.0
            try:
                ok, reason = probe(name, min(limit, left))
            except subprocess.TimeoutExpired:
                ok, reason = False, 'Timeout'
            except Exception as error:
                ok, reason = False, type(error).__name__
            from app.services.system_logs import emit_event
            emit_event('dependency','startup_probe','succeeded' if ok else 'warning',dependency=name,
                       reason=None if ok else reason)
            if ok and clock() <= deadline:
                remaining.remove(name)
                last_success.add(name)
                errors.pop(name, None)
                print(f'{LABEL[name]} 已就绪', flush=True)
            else:
                # Only the child probe's fixed-format error category is accepted.
                errors[name] = reason if reason and reason.replace('_', '').isalnum() and len(reason) <= 64 else 'Unavailable'
                print(f'{LABEL[name]} 检查未通过（{errors[name]}）', flush=True)
        left = deadline - clock()
        if not remaining:
            return True
        if left <= 0:
            break
        sleep(min(interval, left))
    for name in names:
        if name in remaining:
            if name not in checked:
                detail = '本轮未检查'
                if name in errors:
                    detail += f'，上次检查未通过：{errors[name]}'
                elif name in last_success:
                    detail += '，之前检查成功'
            else:
                detail = f'本轮未确认：{errors.get(name, "Timeout")}'
                if name in last_success:
                    detail += '，之前检查成功'
            print(f'依赖等待超时：{LABEL[name]} {detail}', flush=True)
    return False


def main(argv):
    if len(argv) == 4 and argv[1] == '--check':
        try:
            check(argv[2], float(argv[3]))
            return 0
        except Exception as error:
            status = getattr(error, 'status', None)
            suffix = f'_{status}' if isinstance(status, int) and 100 <= status <= 599 else ''
            print(type(error).__name__ + suffix, flush=True)
            return 1
    if len(argv) != 2 or argv[1] not in ('reconcile-instances', 'recover-agent-runs'):
        return 2
    command = argv[1]
    # Committed platform intents can be observed before the checkpoint pool opens.
    names = ('mysql', 'kubernetes') if command == 'reconcile-instances' else ('mysql',)
    if not wait_for(names):
        return 1
    print('基础依赖已就绪，开始执行' + ('实例对账' if command == 'reconcile-instances' else 'Agent 恢复'), flush=True)
    from app.cli import main as cli_main
    return cli_main([command])


if __name__ == '__main__':
    if sys.platform == 'win32':
        import asyncio
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    raise SystemExit(main(sys.argv))
