"""Bounded, read-only Prometheus queries. No caller-controlled URL or raw responses."""
from app.services.system_logs import observe as observe_event
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
import math
from threading import Lock
import time

import httpx

from app.core.config import settings
from .log_sanitizer import redact
from .promql_catalog import ROOT_DISK, window

_cache = OrderedDict()
_lock = Lock()
_workers = ThreadPoolExecutor(max_workers=8, thread_name_prefix='prometheus')


@observe_event('monitoring', 'prometheus', failures_only=True)
def _get(path, **params):
    url = str(settings.prometheus_base_url).rstrip('/') + '/api/v1/' + path
    ttl = settings.prometheus_query_cache_ttl_seconds
    key = (url, tuple(params.items()))
    with _lock:
        cached = _cache.get(key)
        if cached and time.monotonic() - cached[0] < ttl:
            return cached[1]
    response = httpx.get(url, params=params, timeout=settings.prometheus_timeout_seconds,
                         trust_env=False, follow_redirects=False)
    response.raise_for_status()
    payload = response.json()
    if payload.get('status') != 'success':
        raise ValueError('query failed')
    result = payload['data'], bool(payload.get('warnings')), datetime.now(timezone.utc)
    if ttl:
        with _lock:
            _cache[key] = time.monotonic(), result
            while len(_cache) > 128:
                _cache.popitem(last=False)
    return result


def number(value):
    try:
        n = float(value)
        return round(n, 5) if math.isfinite(n) else None
    except (ValueError, TypeError, OverflowError):
        return None


def disk_usage():
    data, warned, collected = _get('query', query=ROOT_DISK)
    return {row['metric']['nodename']: number(row['value'][1]) for row in data['result']
            if row.get('metric', {}).get('nodename')}, warned, collected


def targets():
    data, warned, collected = _get('targets', state='active')
    if not data['activeTargets']:
        raise ValueError('no active targets')
    rows = []
    for item in data['activeTargets']:
        labels = item.get('labels') or {}
        rows.append({'job': str(labels.get('job', ''))[:128], 'instance': redact(labels.get('instance'), 180),
                     'health': item.get('health', 'unknown'), 'last_scrape': item.get('lastScrape'),
                     'last_error': redact(item.get('lastError'), 240)})
    rows.sort(key=lambda r: (r['health'] == 'up', r['job'], r['instance']))
    counts = Counter(row['health'] for row in rows)
    return {'total': len(rows), 'down': counts['down'], 'items': rows[:200]}, warned or len(rows) > 200, collected


def _range(expr, start, end, step):
    payload, warned, _ = _get('query_range', query=expr, start=start, end=end, step=step,
                              timeout=f'{settings.prometheus_timeout_seconds}s')
    rows = payload['result']
    if payload['resultType'] != 'matrix' or len(rows) > 1:
        raise ValueError('expected a single aggregate')
    values = rows[0]['values'] if rows else []
    return {int(t): number(v) for t, v in values}, warned


def history(queries, time_range, resource):
    seconds, step = window(time_range)
    now = int(time.time())
    end = now - now % max(1, settings.prometheus_query_cache_ttl_seconds)
    start = end - seconds
    times = list(range(end, start - 1, -step))[::-1]
    tasks = {name: _workers.submit(_range, expr, times[0], end, step)
             for name, (_, expr) in queries.items()}
    done, pending = wait(tasks.values(), timeout=settings.prometheus_timeout_seconds + 1)
    for task in pending:
        task.cancel()
    series, warnings, count = {}, [], 0
    for name, task in tasks.items():
        try:
            if task not in done:
                raise TimeoutError()
            samples, warned = task.result()
        except Exception:
            points = [None] * len(times)
            series[name] = {'unit': queries[name][0], 'values': points, 'status': 'unavailable'}
            continue
        points = [samples.get(t) for t in times]
        valid = sum(v is not None for v in points)
        count += valid
        if not valid and not warned:
            status = 'no_data'
        elif warned or valid < len(points):
            status = 'partial'
        else:
            status = 'available'
        series[name] = {'unit': queries[name][0], 'values': points, 'status': status}
    statuses = {item['status'] for item in series.values()}
    if statuses == {'unavailable'}:
        status = 'unavailable'
        warnings.append('Prometheus 指标查询失败，请稍后重试或检查服务连接')
    elif not statuses or statuses == {'no_data'}:
        status = 'no_data'
        if resource.get('type') in ('workspace', 'instance'):
            warnings.append('当前时间范围内暂无实例资源使用记录，请启动实例或选择更长的时间范围')
        else:
            warnings.append('当前时间范围内暂无监控数据，请尝试其他时间范围')
    elif 'unavailable' in statuses:
        status = 'partial'
        warnings.append('部分 Prometheus 指标查询失败，其余指标暂无数据' if not count else
                        '部分 Prometheus 指标查询失败，仅展示已取得的数据')
    elif 'partial' in statuses or 'no_data' in statuses:
        status = 'partial'
        warnings.append('部分指标或时间段暂无数据，统计仅包含有效采样点')
    else:
        status = 'available'
    if time_range == '7d' and count:
        status = 'partial'
        warnings.append('保留时间和容量限制可能导致 7 天边界数据不完整')
    return {'resource': resource, 'time_range': time_range, 'step': step, 'source': 'prometheus',
            'collected_at': datetime.fromtimestamp(end, timezone.utc), 'status': status,
            'point_count': count, 'warnings': warnings, 'data': {'timestamps': times, 'series': series}}
