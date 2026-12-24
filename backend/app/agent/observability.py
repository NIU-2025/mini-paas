import logging
import json
import math
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone
from contextlib import aclosing
from threading import Lock
from time import monotonic
import httpx
from langfuse import Langfuse
from app.core.config import settings
from app.core.token_budget import BudgetError, count_object, prepare_messages, request_payload

logger = logging.getLogger('uvicorn.error')
_client = None
_metrics_cache = {}
_metrics_lock = Lock()
_trace_cache = {}
_trace_lock = Lock()
_project_lock = Lock()
_project_cache = {}


def _safe(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except Exception as error:
        logger.warning('Langfuse unavailable: %s', type(error).__name__)
        return None


def create_trace(run_id, conversation_id, user_id, prompt_version=None):
    global _client
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return None
    if _client is None:
        _client = _safe(Langfuse, public_key=settings.langfuse_public_key, secret_key=settings.langfuse_secret_key,
                        host=settings.langfuse_base_url or None, timeout=3)
    if _client is None:
        return None
    metadata = {'run_id': run_id}
    if prompt_version:
        metadata['prompt_version'] = prompt_version
    span = _safe(_client.start_span, name='agent_run', metadata=metadata)
    if span:
        _safe(span.update_trace, name='agent_run', user_id=str(user_id), session_id=conversation_id)
    return span


class ObservedModel:
    def __init__(self, model, trace, model_name):
        self.model, self.trace, self.model_name = model, trace, model_name

    def _prepare(self, messages, scene):
        bound = getattr(self.model, 'kwargs', None)
        options = {key: bound[key] for key in ('tools', 'tool_choice', 'functions', 'function_call', 'response_format')
                   if isinstance(bound, dict) and key in bound}
        try:
            return prepare_messages(messages, options, scene=scene)
        except BudgetError as error:
            try:
                estimated = count_object(request_payload(messages, options))
            except BudgetError:
                estimated = None
            logger.warning('internal_token_budget rejected scene=%s code=%s before=%s input_limit=%s safety_margin=%s',
                           scene, error.code, estimated, settings.internal_budget_input_tokens, settings.internal_budget_safety_tokens)
            raise

    @staticmethod
    def _provider_error(error):
        code = getattr(error, 'code', None)
        body = getattr(error, 'body', None)
        if not code and isinstance(body, dict):
            nested = body.get('error')
            code = body.get('code') or (nested.get('code') if isinstance(nested, dict) else None)
        if code == 'context_length_exceeded':
            raise BudgetError('PROVIDER_CONTEXT_EXCEEDED', '模型上下文超限，请缩短问题或联系管理员调低内部预算。') from None
        from app.services.personal_model_config import ModelConfigError
        from app.core.model_transport import ModelDestinationError, network_error_message
        if isinstance(error, ModelDestinationError):
            raise ModelConfigError(network_error_message(error)) from None
        status = getattr(error, 'status_code', None)
        if status in (401, 402, 403):
            raise ModelConfigError('个人模型认证、权限或余额不足，请检查模型服务设置。') from None
        if status == 429:
            raise ModelConfigError('个人模型服务已限流，请稍后重试。') from None
        if status in (400, 404, 422):
            raise ModelConfigError('个人模型拒绝请求，请核对模型、协议和工具调用能力。') from None
        if type(error).__module__.startswith(('openai', 'httpx', 'httpcore')):
            raise ModelConfigError(network_error_message(error)) from None
        raise error

    async def ainvoke(self, messages, *, generation_name='model_call'):
        messages, stats = self._prepare(messages, 'agent' if generation_name == 'model_call' else generation_name)
        generation = _safe(self.trace.start_generation, name=generation_name, model=self.model_name) if self.trace else None
        try:
            if generation:
                _safe(generation.update, metadata={'internal_budget': stats})
            try:
                result = await self.model.ainvoke(messages)
            except Exception as error:
                self._provider_error(error)
            if generation and result.usage_metadata:
                usage = result.usage_metadata
                _safe(generation.update, usage_details={'input': usage.get('input_tokens', 0),
                                                        'output': usage.get('output_tokens', 0)})
            return result
        finally:
            if generation:
                _safe(generation.end)

    async def astream(self, messages, *, generation_name='model_call'):
        messages, stats = self._prepare(messages, 'agent' if generation_name == 'model_call' else generation_name)
        generation = _safe(self.trace.start_generation, name='model_call', model=self.model_name) if self.trace else None
        usage = {}
        try:
            if generation:
                _safe(generation.update, metadata={'internal_budget': stats})
            async with aclosing(self.model.astream(messages)) as stream:
                async for chunk in stream:
                    for source, target in (('input_tokens', 'input'), ('output_tokens', 'output')):
                        value = (chunk.usage_metadata or {}).get(source)
                        if value is not None:
                            usage[target] = usage.get(target, 0) + value
                    yield chunk
        except Exception as error:
            self._provider_error(error)
        finally:
            if generation:
                if usage:
                    _safe(generation.update, usage_details=usage)
                _safe(generation.end)


def resolve_project_id():
    if settings.langfuse_project_id:
        return settings.langfuse_project_id
    if not settings.langfuse_base_url or not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return None
    key = (settings.langfuse_base_url, settings.langfuse_public_key)
    with _project_lock:
        cached = _project_cache.get(key)
        if cached and monotonic() - cached[0] < 300:
            return cached[1]
        project_id = None
        try:
            response = httpx.get(settings.langfuse_base_url.rstrip('/') + '/api/public/projects',
                auth=(settings.langfuse_public_key, settings.langfuse_secret_key), timeout=5, follow_redirects=False)
            response.raise_for_status()
            projects = response.json()['data']
            if len(projects) == 1:
                project_id = projects[0]['id']
        except Exception as error:
            logger.warning('Langfuse project lookup unavailable: %s', type(error).__name__)
        _project_cache.clear()
        _project_cache[key] = (monotonic(), project_id)
        return project_id


def fetch_metrics(days):
    unavailable = {'status': 'unavailable', 'tokens': None, 'cost': None, 'updated_at': None}
    if not settings.langfuse_secret_key or not settings.langfuse_base_url:
        return unavailable
    project_id = resolve_project_id()
    if not project_id:
        return unavailable
    with _metrics_lock:
        cached = _metrics_cache.get(days)
        if cached and monotonic() - cached[0] < max(5, settings.langfuse_metrics_cache_ttl_seconds):
            return cached[1]
        now = datetime.now(timezone.utc)
        query = {'view': 'observations', 'metrics': [{'measure': 'totalTokens', 'aggregation': 'sum'},
                 {'measure': 'totalCost', 'aggregation': 'sum'}], 'dimensions': [],
                 'filters': [{'column': 'traceName', 'operator': '=', 'value': 'agent_run', 'type': 'string'},
                             {'column': 'type', 'operator': '=', 'value': 'GENERATION', 'type': 'string'}],
                 'fromTimestamp': (now - timedelta(days=days)).isoformat(), 'toTimestamp': now.isoformat(),
                 'config': {'row_limit': 1}}
        try:
            response = httpx.get(settings.langfuse_base_url.rstrip('/') + '/api/public/v2/metrics',
                params={'query': json.dumps(query)}, headers={'Authorization': f'Bearer {settings.langfuse_secret_key}',
                'langfuse-project-id': project_id}, timeout=5, follow_redirects=False)
            response.raise_for_status()
            rows = response.json()['data']
            row = rows[0] if rows else {}
            result = {'status': 'available', 'tokens': row.get('sum_totalTokens'), 'cost': row.get('sum_totalCost'),
                      'updated_at': now.isoformat()}
            _metrics_cache[days] = (monotonic(), result)
            return result
        except Exception as error:
            logger.warning('Langfuse metrics unavailable: %s', type(error).__name__)
            if cached:
                result = {**cached[1], 'status': 'stale' if cached[1]['updated_at'] else 'unavailable'}
                _metrics_cache[days] = (monotonic(), result)
                return result
            _metrics_cache[days] = (monotonic(), unavailable)
            return unavailable


def fetch_trace(trace_id, cursor=None):
    unavailable = {'status': 'unavailable', 'items': [], 'cursor': None, 'updated_at': None}
    if not settings.langfuse_secret_key or not settings.langfuse_base_url:
        return unavailable
    project_id = resolve_project_id()
    if not project_id:
        return unavailable
    key = (trace_id, cursor)
    with _trace_lock:
        cached = _trace_cache.get(key)
        if cached and monotonic() - cached[0] < max(5, settings.langfuse_trace_cache_ttl_seconds):
            return cached[1]
    params = {'traceId': trace_id, 'limit': 100, 'fields': 'basic,time,model,usage,metrics'}
    if cursor:
        params['cursor'] = cursor
    try:
        response = httpx.get(settings.langfuse_base_url.rstrip('/') + '/api/public/v2/observations',
            params=params, headers={'Authorization': f'Bearer {settings.langfuse_secret_key}',
            'langfuse-project-id': project_id}, timeout=5, follow_redirects=False)
        response.raise_for_status()
        payload = response.json()
        allowed = {'id', 'traceId', 'parentObservationId', 'type', 'name', 'startTime', 'endTime',
                   'latency', 'model', 'usageDetails', 'totalCost'}
        result = {'status': 'available', 'items': [{k: v for k, v in row.items() if k in allowed}
                  for row in payload['data']], 'cursor': payload.get('meta', {}).get('cursor'),
                  'updated_at': datetime.now(timezone.utc).isoformat()}
    except Exception as error:
        logger.warning('Langfuse trace unavailable: %s', type(error).__name__)
        result = {**cached[1], 'status': 'stale' if cached[1]['updated_at'] else 'unavailable'} if cached else unavailable
    with _trace_lock:
        if len(_trace_cache) >= 100 and key not in _trace_cache:
            _trace_cache.pop(next(iter(_trace_cache)))
        _trace_cache[key] = (monotonic(), result)
    return result


def trace_summary(trace_id, duration_ms):
    """Summarize complete observation pages; never treat partial results as complete."""
    fallback = _nonnegative_number(duration_ms)
    duration = float(fallback / 1000) if fallback is not None else None
    unavailable = {'duration_seconds': duration, 'total_cost_usd': None,
                   'cost_available': False, 'generation_count': None}
    if not trace_id:
        return unavailable
    cursor, seen, generation_count, total = None, set(), 0, Decimal(0)
    cost_available, root_found = True, False
    deadline = monotonic() + 10
    while True:
        if monotonic() >= deadline or cursor in seen:
            return unavailable
        seen.add(cursor)
        page = fetch_trace(trace_id, cursor)
        if page['status'] != 'available':
            return unavailable
        for item in page['items']:
            if not root_found and item.get('name') == 'agent_run' and not item.get('parentObservationId'):
                root_latency = _nonnegative_number(item.get('latency'))
                if root_latency is not None:
                    duration = float(root_latency)
                    root_found = True
            if item.get('type') == 'GENERATION':
                generation_count += 1
                cost = _nonnegative_number(item.get('totalCost'))
                if cost is None:
                    cost_available = False
                else:
                    total += cost
        cursor = page.get('cursor')
        if not cursor:
            total_cost = float(total) if cost_available else None
            if total_cost is not None and not math.isfinite(total_cost):
                total_cost, cost_available = None, False
            return {'duration_seconds': duration, 'total_cost_usd': total_cost,
                    'cost_available': cost_available, 'generation_count': generation_count}


def _nonnegative_number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number >= 0 and math.isfinite(float(number)) else None
