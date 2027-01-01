"""Request-scoped observations. Only confirmed HTTP sends create model attempts."""
import asyncio
import logging
import re
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from datetime import timedelta
from time import monotonic
from uuid import uuid4

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError

from contextlib import nullcontext
from app.services import system_logs as logs
from app.agent import retrieval_details as rag
from app.agent.runs import utcnow
from app.core.config import settings
from app.core.token_budget import BudgetError
from app.db.session import SessionLocal
from app.models.agent import AgentModelCall, AgentRun, AgentTraceStep

_context = ContextVar('agent_trace_context', default=None)
_request = ContextVar('agent_model_request', default=None)
_intent_deadline = ContextVar('agent_intent_deadline', default=None)
_remote = ContextVar('agent_remote_parent', default=None)
logger = logging.getLogger(__name__)


def identifier(value):
    if isinstance(value, str) and re.fullmatch(r'[\w./:+-]{1,128}', value) and not value.lower().startswith(('sk-', 'bearer')):
        return value


def number(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def usage_fields(raw, kind='llm', source='provider_response'):
    data = raw if isinstance(raw, dict) else {}
    total = number(data.get('total_tokens'))
    inp = out = unit = quantity = None
    if kind == 'llm':
        inp = number(data.get('prompt_tokens', data.get('input_tokens')))
        out = number(data.get('completion_tokens', data.get('output_tokens')))
        complete = None not in (inp, out, total) and inp + out == total
    else:
        for key in ('search_units', 'documents', 'requests'):
            if number(data.get(key)) is not None:
                unit, quantity = key, data[key]
                break
        complete = total is not None
    known = any(n is not None for n in (inp, out, total, quantity))
    return dict(input_tokens=inp, output_tokens=out, total_tokens=total, unit=unit, quantity=quantity,
                usage_source=source if known else 'missing',
                usage_completeness='complete' if complete else 'partial' if known else 'unavailable')


@asynccontextmanager
async def intent_timeout():
    async with asyncio.timeout(settings.agent_intent_timeout_seconds) as deadline:
        token = _intent_deadline.set(deadline)
        try:
            yield
        finally:
            _intent_deadline.reset(token)


def error_code(exc, dependency=None):
    deadline = _intent_deadline.get()
    if isinstance(exc, asyncio.CancelledError) and deadline and deadline.expired():
        return 'TIMEOUT'
    if isinstance(exc, BudgetError):
        return exc.code
    if isinstance(exc, (asyncio.CancelledError, GeneratorExit)) or type(exc).__name__ == 'RunCancelled':
        return 'CANCELLED'
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)) or type(exc).__name__ == 'APITimeoutError':
        return 'TIMEOUT'
    if isinstance(exc, SQLAlchemyError):
        return 'DATABASE_ERROR'
    status = getattr(exc, 'status_code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
    if type(exc).__name__=='ApiException':
        return logs.classify_error(exc,'kubernetes','kubernetes')['diagnostic_code']
    if dependency in ('llm','embedding','reranker') and status in (401,403,429):
        return logs.classify_error(exc,'model_attempt',dependency)['diagnostic_code']
    if isinstance(exc, httpx.TransportError):
        return 'NETWORK_ERROR'
    if status or isinstance(exc, (ValueError, KeyError)):
        return 'RESPONSE_ERROR'
    return 'AGENT_ERROR'


def persist(write):
    for attempt in range(2):
        try:
            with SessionLocal.begin() as db:
                write(db)
            return True
        except Exception as exc:
            logger.warning('Agent observation write failed attempt=%s type=%s', attempt + 1, type(exc).__name__)
    logs.emit_event('agent','observation_persist','failed',dependency='mysql',code='OBSERVATION_WRITE_FAILED')
    return False


def cleanup():
    cutoff = utcnow() - timedelta(days=settings.agent_trace_retention_days)
    def purge(db):
        ids = db.scalars(select(AgentTraceStep.id).where(AgentTraceStep.started_at < cutoff)
                         .order_by(AgentTraceStep.started_at).limit(1000)).all()
        if ids:
            db.execute(delete(AgentTraceStep).where(AgentTraceStep.id.in_(ids)))
    persist(purge)


@contextmanager
def run_scope(run_id, user_id):
    token = _context.set((run_id, user_id, None))
    try:
        with logs.bind(run_id=run_id,actor_user_id=user_id,correlation_id=run_id,health={}):
            yield
    finally:
        _context.reset(token)


class Step:
    def __init__(self, stage, kind='stage', *, tool=None, observation=None):
        self.context = _context.get()
        self.id = str(uuid4())
        self.stage = stage
        self.kind = kind
        self.tool = tool
        self.span = observation
        self.observation = identifier(getattr(observation, 'id', None))
        self.status = 'succeeded'
        self.code = None
        self.start = utcnow()
        self.clock = monotonic()
        self.error_detail = None
        self.details = None
        self.buffer = None
        self.children = []

    def set_details(self, value):
        if self.context:
            try:
                self.details = rag.clean(self.stage, value)
            except Exception:
                rag.log.warning('Invalid retrieval details omitted')

    def __enter__(self):
        if self.context:
            parent_step = rag.current.get()
            if (self.stage in ('retrieval_auth', 'initial_pack') and parent_step
                    and parent_step.stage == 'tool_dispatch' and parent_step.context
                    and parent_step.context[:2] == self.context[:2]):
                # The worker thread inherits the tool scope. Batch extra local rows
                # with the dispatch, outside the retrieval deadline.
                self.buffer = parent_step.children
            self.local_token = rag.current.set(self)
            if self.stage == 'tool_dispatch':
                self.search_token = rag.search.set(self.id)
            if self.stage in rag.FIELDS:
                rag.record(self, state='unknown')
            self.token = _context.set((*self.context[:2], self.id))
            parent = _remote.get()
            self.owns_span = callable(getattr(parent, 'start_span', None)) and self.span is None
            if self.owns_span:
                from app.agent.observability import _safe
                self.span = _safe(parent.start_span, name=self.stage, metadata={'step_id': self.id})
                self.observation = identifier(getattr(self.span, 'id', None))
            self.remote_token = _remote.set(self.span)
        return self

    def set_error(self, exc=None, dependency=None, code=None):
        if not self.error_detail:
            self.error_detail = logs.classify_error(exc,self.stage,dependency,code or self.code)
            self.error_detail['event_id'] = logs.uid()

    def finish(self, exc):
        if exc and not self.code:
            self.code = error_code(exc)
            self.status = 'cancelled' if self.code == 'CANCELLED' else 'failed'
        if self.context:
            run_id, user_id, parent = self.context
            if self.status in ('warning','failed','unknown') and not self.error_detail:
                self.set_error(exc, {'dense_search':'qdrant','bm25_search':'qdrant','query_embedding':'embedding',
                                     'reranker':'reranker'}.get(self.stage))
            if self.stage=='router_format_retry' and self.status=='succeeded':
                health = logs.context.get().get('health')
                if health is not None:
                    health['recovered'] = True
            detail = self.error_detail or {}
            origin = logs.origin(exc)
            if origin and origin[0] and detail:
                detail['cause_step_id'] = origin[0]
            if isinstance(exc,BudgetError) and not (origin and origin[0]):
                self.details = dict(self.details or {},budget=exc.measurement)
            event_id = logs.emit_event('agent',self.stage,self.status,run_id=run_id,actor_user_id=user_id,
                    step_id=self.id,tool_call_id=self.tool,observation_id=self.observation,
                    event_id=detail.get('event_id'),code=detail.get('diagnostic_code',self.code),
                    dependency=detail.get('dependency'),http_status=detail.get('http_status'),error=exc,
                    duration_ms=int(1000*(monotonic()-self.clock)),cause_event_id=origin and origin[1])
            if detail:
                health = logs.context.get().get('health')
                if health is not None:
                    if self.status=='warning':
                        health['degraded'] = True
                    if self.stage not in ('prompt_router','router_format_retry'):
                        health['unresolved'] = True
                if exc and (not origin or not origin[0]):
                    try:
                        exc._mini_failure = (self.id,origin[1] if origin else event_id)
                    except Exception:
                        pass
            rag.current.reset(self.local_token)
            if self.stage == 'tool_dispatch':
                rag.search.reset(self.search_token)
            _context.reset(self.token)
            _remote.reset(self.remote_token)
            if self.owns_span and self.span:
                from app.agent.observability import _safe
                _safe(self.span.end)
            run_id, user_id, parent = self.context
            return dict(id=self.id, run_id=run_id, user_id=user_id, parent_step_id=parent,
                        tool_call_id=self.tool, step_kind=self.kind, stage_code=self.stage,
                        started_at=self.start, finished_at=utcnow(), status=self.status, error_code=self.code,
                        duration_ms=None if self.status == 'skipped' else int(1000 * (monotonic() - self.clock)),
                        observation_id=self.observation, details=self.details, event_id=event_id, error_detail=self.error_detail)

    def save(self, values):
        if self.buffer is not None:
            self.buffer.append(values)
            return
        children = list(self.children)

        def write(db):
            db.merge(AgentTraceStep(**values))
            if children:
                db.execute(AgentTraceStep.__table__.insert(), children)

        persist(write)

    def __exit__(self, typ, exc, tb):
        values = self.finish(exc)
        if values:
            self.save(values)

    async def __aenter__(self):
        return self.__enter__()

    async def __aexit__(self, typ, exc, tb):
        values = self.finish(exc)
        if values:
            await asyncio.to_thread(self.save, values)


class Stages:
    """Collect short orchestration spans without a database round trip per timer."""
    def __init__(self):
        self.rows = []

    @contextmanager
    def measure(self, name):
        step = Step(name)
        step.__enter__()
        error = None
        try:
            yield step
        except BaseException as exc:
            error = exc
            raise
        finally:
            values = step.finish(error)
            if values:
                self.rows.append(values)

    async def flush(self):
        if self.rows:
            rows, self.rows = self.rows, []
            await asyncio.to_thread(persist, lambda db: db.execute(AgentTraceStep.__table__.insert(), rows))


def skipped_retrieval(stages, rerank_status='skipped'):
    context = _context.get()
    if not context or not stages:
        return
    run_id, user_id, parent = context
    rows = [dict(id=str(uuid4()), run_id=run_id, user_id=user_id, parent_step_id=parent,
                 stage_code=name, step_kind='retrieval', started_at=utcnow(), status='skipped',
                 details=rag.clean(name, dict(schema_version=1, stage=name, search_id=rag.search.get(),
                                   state=rerank_status if name == 'reranker' else 'skipped')))
            for name in stages]
    persist(lambda db: db.execute(AgentTraceStep.__table__.insert(), rows))


class Request:
    def __init__(self, step, model_name, kind):
        self.step = step
        self.kind = kind
        self.model = identifier(model_name)
        self.logical_id = str(uuid4())
        self.attempt = 0
        self.fields = usage_fields(None, kind)
        self.request_id = None
        self.raw = False

    on_evidence_sent = None

    def confirm_evidence(self):
        callback, self.on_evidence_sent = self.on_evidence_sent, None
        if callback:
            callback()

    def sent(self):
        if not self.step.context:
            return
        if self.attempt:
            self.close('unknown', 'RETRIED')
        self.attempt += 1
        self.id = str(uuid4())
        self.clock = monotonic()
        self.request_id = None
        self.raw = False
        self.fields = usage_fields(None, self.kind)
        run_id, user_id, _ = self.step.context
        values = dict(id=self.id, run_id=run_id, user_id=user_id, logical_call_id=self.logical_id,
                      step_id=self.step.id, stage_code=self.step.stage, model_kind=self.kind, model_name=self.model,
                      provider='openai_compatible' if self.kind == 'llm' else 'generic',
                      observation_id=self.step.observation, attempt_no=self.attempt, status='started',
                      started_at=utcnow(), **self.fields)
        self.initial = values
        persist(lambda db: db.merge(AgentModelCall(**values)))

    def observe(self, usage, source='provider_response'):
        if source == 'provider_sdk' and self.raw:
            return
        fields = usage_fields(usage, self.kind, source)
        if fields['usage_source'] != 'missing':
            self.fields = fields
        if source == 'provider_response' and usage:
            self.raw = True

    def close(self, status, code=None):
        if not self.attempt:
            return
        logs.emit_event('model','model_attempt',status,model_kind=self.kind,model_name=self.model,attempt=self.attempt,
                        resource_id=self.id,step_id=self.step.id,provider_request_id=self.request_id,
                        http_status=(self.step.error_detail or {}).get('http_status'),
                        code=(self.step.error_detail or {}).get('diagnostic_code',code),dependency=self.kind,cause_event_id=(self.step.error_detail or {}).get('event_id'))
        values = dict(**self.fields, status=status, stage_code=self.step.stage, finished_at=utcnow(),
                      error_code=code, duration_ms=int(1000 * (monotonic() - self.clock)),
                      provider_request_id=self.request_id)
        if status != 'succeeded' and values['usage_completeness'] == 'complete':
            values['usage_completeness'] = 'partial'
        def complete(db):
            changed = db.execute(update(AgentModelCall).where(AgentModelCall.id == self.id,
                AgentModelCall.status == 'started').values(**values))
            if not changed.rowcount and not db.get(AgentModelCall, self.id):
                db.add(AgentModelCall(**{**self.initial, **values}))
        if not persist(complete):
            # Mark a known gap even when neither the initial nor the final insert survived.
            persist(lambda db: db.execute(update(AgentRun).where(AgentRun.id == self.initial['run_id'])
                                          .values(accounting_incomplete=True)))

    def fail(self, exc):
        body = getattr(exc, 'body', None)
        if isinstance(body, dict):
            self.observe(body.get('usage'))
        self.step.code = error_code(exc,self.kind)
        self.step.set_error(exc,self.kind)
        self.step.status = 'cancelled' if self.step.code == 'CANCELLED' else 'failed'


@asynccontextmanager
async def model_request(step, model):
    call = Request(step, model, 'llm')
    token = _request.set(call)
    try:
        yield call
    except BaseException as exc:
        call.fail(exc)
        raise
    finally:
        _request.reset(token)
        if call.attempt:
            await asyncio.to_thread(call.close, step.status, step.code)


def observe_chunk(chunk):
    call = _request.get()
    if call and isinstance(chunk, dict):
        call.observe(chunk.get('usage'))
        call.request_id = call.request_id or identifier(chunk.get('id'))


def _sent_callback():
    # The proxy CONNECT exchange can share the same trace extension as the POST.
    posting = False

    def sent(event, info):
        nonlocal posting
        if event.endswith('.send_request_headers.started'):
            posting = getattr(info.get('request'), 'method', None) == b'POST'
        if posting and event.endswith('.send_request_headers.complete'):
            posting = False
            return True
        return False
    return sent


async def on_request(request):
    call = _request.get()
    if call:
        sent = _sent_callback()
        async def trace(event, info):
            if sent(event, info):
                await asyncio.to_thread(call.sent)
            elif call.attempt and event.endswith('.send_request_body.complete'):
                call.confirm_evidence()
        request.extensions['trace'] = trace


async def on_response(response):
    call = _request.get()
    if call:
        call.request_id = identifier(response.headers.get('x-request-id'))


@contextmanager
def reranking(model, client):
    outer = rag.current.get()
    with (nullcontext(outer) if outer and outer.stage == 'reranker' else Step('reranker', 'model')) as step:
        call = Request(step, model, 'reranker')
        def on_send(request):
            sent = _sent_callback()
            def trace(event, info):
                if sent(event, info):
                    call.sent()
            request.extensions['trace'] = trace
        if step.context:
            client.event_hooks['request'].append(on_send)
        try:
            yield call
        except BaseException as exc:
            call.fail(exc)
            raise
        finally:
            call.close(step.status, step.code)
