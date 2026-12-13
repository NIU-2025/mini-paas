"""Bounded, read-only Prometheus queries. No caller-controlled URL or raw responses."""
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
            samples, warned = {}, True
        points = [samples.get(t) for t in times]
        valid = [v for v in points if v is not None]
        count += len(valid)
        status = 'unavailable' if not valid else 'partial' if warned or len(valid) != len(points) else 'available'
        series[name] = {'unit': queries[name][0], 'values': points, 'status': status}
    if count == 0:
        warnings.append('Prometheus 暂不可用或该范围暂无数据')
    elif any(item['status'] != 'available' for item in series.values()):
        warnings.append('部分指标或时间段暂无数据，统计仅包含有效采样点')
    if time_range == '7d':
        warnings.append('保留时间和容量限制可能导致 7 天边界数据不完整')
    status = 'unavailable' if not count else 'partial' if warnings else 'available'
    return {'resource': resource, 'time_range': time_range, 'step': step, 'source': 'prometheus',
            'collected_at': datetime.fromtimestamp(end, timezone.utc), 'status': status,
            'point_count': count, 'warnings': warnings, 'data': {'timestamps': times, 'series': series}}
