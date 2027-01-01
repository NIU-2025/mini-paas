import logging
from threading import Lock
from contextlib import aclosing
from app.agent import accounting
from contextlib import asynccontextmanager
from langchain_openai import ChatOpenAI as BaseChatOpenAI
from langfuse import Langfuse
from app.core.config import settings
from app.core.token_budget import BudgetError, count_object, prepare_messages, request_payload

from app.services.personal_model_config import ModelConfigError

logger = logging.getLogger('uvicorn.error')
_client = None
_client_lock = Lock()


def _safe(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except Exception as error:
        from app.services.system_logs import emit_event
        emit_event('observability','langfuse_sdk','warning',dependency='langfuse',error=error)
        logger.warning('Langfuse unavailable: %s', type(error).__name__)
        return None


def initialize_langfuse():
    global _client
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return None
    with _client_lock:
        if _client is None:
            _client = _safe(Langfuse, public_key=settings.langfuse_public_key,
                            secret_key=settings.langfuse_secret_key, host=settings.langfuse_base_url or None,
                            timeout=settings.langfuse_upload_timeout_seconds)
        return _client


def create_trace(run_id, conversation_id, user_id, prompt_version=None):
    client = initialize_langfuse()
    if client is None:
        return None
    metadata = {'run_id': run_id}
    if prompt_version:
        metadata['prompt_version'] = prompt_version
    span = _safe(client.start_span, name='agent_run', metadata=metadata)
    if span:
        _safe(span.update_trace, name='agent_run', user_id=str(user_id), session_id=conversation_id)
    return span


class TransientModelError(ModelConfigError):
    pass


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
        from app.core.model_transport import ModelDestinationError, network_error_message
        if isinstance(error, ModelDestinationError):
            raise ModelConfigError(network_error_message(error)) from None
        status = getattr(error, 'status_code', None)
        if status in (401, 402, 403):
            raise ModelConfigError('个人模型认证、权限或余额不足，请检查模型服务设置。') from None
        if status == 429 or isinstance(error,TimeoutError) or type(error).__name__ in ("APITimeoutError","ReadTimeout","ConnectTimeout"):
            raise TransientModelError("个人模型服务已限流，请稍后重试。" if status==429 else "个人模型请求超时，请稍后重试。") from None
        if status in (400, 404, 422):
            raise ModelConfigError('个人模型拒绝请求，请核对模型、协议和工具调用能力。') from None
        if type(error).__module__.startswith(('openai', 'httpx', 'httpcore')):
            raise ModelConfigError(network_error_message(error)) from None
        raise error

    @asynccontextmanager
    async def _request(self, messages, name):
        generation = _safe(self.trace.start_generation, name=name, model=accounting.identifier(self.model_name)) if self.trace else None
        try:
            async with accounting.Step(name, 'model', observation=generation) as step:
                messages, stats = self._prepare(messages, 'agent' if name == 'model_call' else name)
                from app.services import system_logs
                health = system_logs.context.get().get("health",{})
                if stats.get("tool_compression"):
                    step.details = dict(budget=stats["tool_compression"])
                    health.update(degraded=True, compressed=True)
                if stats.get("removed_history_turns") or stats.get("trimmed_summary"):
                    health.update(degraded=True, history_limited=True)
                if generation:
                    _safe(generation.update, metadata={"internal_budget": stats, 'step_id': step.id})
                async with accounting.model_request(step, self.model_name) as call:
                    yield messages, call
                    if generation:
                        details = {key: call.fields[key + '_tokens'] for key in ('input', 'output')
                                   if call.fields[key + '_tokens'] is not None}
                        if details:
                            _safe(generation.update, usage_details=details)
                        if step.stage != name:
                            _safe(generation.update, name=step.stage)
        except BudgetError:
            raise
        except Exception as error:
            self._provider_error(error)
        finally:
            if generation:
                _safe(generation.end)

    @staticmethod
    def _record(call, response):
        metadata = getattr(response, 'response_metadata', None)
        raw = metadata.get('token_usage') if isinstance(metadata, dict) else None
        if raw:
            call.observe(raw)
        else:
            call.observe(getattr(response, 'usage_metadata', None), 'provider_sdk')

    async def ainvoke(self, messages, *, generation_name='model_call'):
        async with self._request(messages, generation_name) as (prepared, call):
            result = await self.model.ainvoke(prepared)
            self._record(call, result)
            return result

    async def astream(self, messages, *, generation_name='model_call', evidence_trace=None):
        from app.services import system_logs
        health = system_logs.context.get().get("health",{})
        for attempt in range(2):
            started = False
            try:
                async with aclosing(self._stream_once(messages,generation_name,evidence_trace)) as stream:
                    async for chunk in stream:
                        started = True
                        yield chunk
                return
            except TransientModelError:
                if (started or attempt or health.get("model_retry") or health.get("protect_write") is not False
                        or generation_name not in ("model_call","knowledge_answer")):
                    raise
                health.update(model_retry=True,degraded=True)
                import asyncio
                await asyncio.sleep(0.25)

    async def _stream_once(self,messages,generation_name,evidence_trace):
        planning = answered = False
        async with self._request(messages, generation_name) as (prepared, call):
            if evidence_trace:
                evidence_trace.prepared(prepared, call)
            async with aclosing(self.model.astream(prepared)) as stream:
                async for chunk in stream:
                    call.confirm_evidence()
                    self._record(call, chunk)
                    planning |= bool(getattr(chunk, 'tool_call_chunks', None) or getattr(chunk, 'tool_calls', None))
                    answered |= bool(chunk.content)
                    yield chunk
            if generation_name == 'model_call':
                if planning:
                    call.step.stage = 'tool_planning'
                elif answered:
                    call.step.stage = 'final_answer'


class ChatOpenAI(BaseChatOpenAI):
    # Capture provider fields before the SDK supplies defaults for omitted counters.
    def _convert_chunk_to_generation_chunk(self, chunk, *args, **kwargs):
        accounting.observe_chunk(chunk)
        return super()._convert_chunk_to_generation_chunk(chunk, *args, **kwargs)
