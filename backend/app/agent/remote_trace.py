"""On-demand Langfuse observations. The caller has already checked run ownership."""
import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import logging
import re
from threading import BoundedSemaphore, Lock
from time import monotonic

import httpx

from app.core.config import settings

_cache = OrderedDict()
_lock = Lock()
_slots = BoundedSemaphore(4)
logger = logging.getLogger(__name__)


def _safe_row(row, trace_id):
    if not isinstance(row, dict) or row.get('traceId', trace_id) != trace_id:
        raise ValueError()
    result = {}
    for field in ('id', 'parentObservationId', 'type', 'name', 'startTime', 'endTime', 'level'):
        value = row.get(field)
        if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.:+-]{1,100}', value) and not value.startswith('sk-'):
            result[field] = value
    if 'id' not in result:
        raise ValueError()
    return result


async def _pages(ids, start, items, progress, deadline):
    def remaining():
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError()
        return left

    client = await asyncio.to_thread(httpx.AsyncClient,
        base_url=settings.langfuse_base_url.rstrip('/') + '/api/public/', follow_redirects=False)
    async with client:
        project = settings.langfuse_project_id
        if not project:
            response = await client.get('projects', auth=(settings.langfuse_public_key, settings.langfuse_secret_key),
                                        timeout=remaining())
            projects = response.raise_for_status().json()['data']
            if len(projects) != 1 or not projects[0]['id']:
                raise ValueError()
            project = projects[0]['id']
        headers = {'Authorization': 'Bearer ' + settings.langfuse_secret_key, 'langfuse-project-id': project}
        for index, trace_id in enumerate(ids):
            cursor = start if index == 0 else None
            seen = set()
            while True:
                params = {'traceId': trace_id, 'limit': 100, 'fields': 'basic,time'}
                if cursor:
                    params['cursor'] = cursor
                response = await client.get('v2/observations', params=params, headers=headers, timeout=remaining())
                payload = response.raise_for_status().json()
                rows = payload['data']
                if not isinstance(rows, list) or len(rows) > 100:
                    raise ValueError()
                if cursor and any(row.get('traceId') != trace_id for row in rows):
                    raise ValueError()
                items.extend(_safe_row(row, trace_id) for row in rows)
                progress['pages'] += 1
                cursor = payload.get('meta', {}).get('cursor')
                if not cursor:
                    break
                if not isinstance(cursor, str) or cursor in seen or len(cursor) > 1024:
                    raise ValueError()
                seen.add(cursor)
                if progress['pages'] >= 50:
                    raise OverflowError()
            if not rows and not seen:
                progress['missing'] = True


async def fetch_trace(trace_ids, cursor=None):
    ids = (trace_ids,) if isinstance(trace_ids, str) else tuple(trace_ids or ())
    result = dict(source='langfuse', status='unavailable', items=[], last_updated=None, cursor=None)
    if not ids:
        return dict(result, safe_reason='未记录远程链路')
    if not (settings.langfuse_base_url and settings.langfuse_secret_key and
            (settings.langfuse_project_id or settings.langfuse_public_key)):
        return dict(result, safe_reason='Langfuse 未配置')
    key = (settings.langfuse_base_url, settings.langfuse_project_id, settings.langfuse_public_key, ids, cursor)
    with _lock:
        cached = _cache.get(key)
        if cached and monotonic() - cached[0] < settings.langfuse_trace_cache_ttl_seconds:
            return cached[1]
    if not _slots.acquire(blocking=False):
        return dict(cached[1] if cached else result, status='stale' if cached else 'unavailable', safe_reason='远程查询繁忙')
    items, progress = [], {'pages': 0, 'missing': False}
    reason = None
    http_status = None
    try:
        timeout = settings.langfuse_query_timeout_seconds
        async with asyncio.timeout(timeout):
            await _pages(ids, cursor, items, progress, monotonic() + timeout)
        if not items or progress['missing']:
            reason = '远程链路尚未同步完整'
    except (TimeoutError, httpx.TimeoutException):
        reason = '远程查询超时'
    except httpx.HTTPStatusError as exc:
        http_status = status = exc.response.status_code
        logger.warning('Langfuse response status=%d', status)
        reason = ('远程认证失败' if status in (401, 403) else '远程请求限流' if status == 429
                  else '远程服务异常' if status >= 500 else '远程请求被拒绝')
    except httpx.RequestError:
        reason = '远程网络异常'
    except OverflowError:
        reason = '远程分页已达到查询上限'
    except Exception as exc:
        logger.warning('Langfuse query failed: %s', type(exc).__name__)
        reason = '远程响应格式异常'
    finally:
        _slots.release()
    # Record actual remote reads only. Empty responses still prove the service answered.
    from app.services.system_logs import emit_event
    if reason != '远程分页已达到查询上限':
        failed = bool(reason and reason != '远程链路尚未同步完整')
        emit_event('observability','trace_query','unavailable' if failed else 'succeeded',
                   trace_id=ids[0], dependency='langfuse', code='TRACE_QUERY_FAILED' if failed else None,
                   http_status=http_status)
    if reason and not items:
        return dict(cached[1] if cached else result, status='stale' if cached else 'unavailable', safe_reason=reason)
    result.update(items=items, status='partial' if reason else 'available', safe_reason=reason,
                  last_updated=datetime.now(timezone.utc).isoformat(), pages=progress['pages'])
    if not reason:
        with _lock:
            _cache[key] = (monotonic(), result)
            while len(_cache) > 64:
                _cache.popitem(last=False)
    return result
