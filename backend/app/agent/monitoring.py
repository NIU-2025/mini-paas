from concurrent.futures import ThreadPoolExecutor, wait

from sqlalchemy import func, select

from app.agent.observability import fetch_trace, trace_summary
from app.core.config import settings
from app.models import User
from app.models.agent import AgentRun

_cost_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='agent-cost')
_FINAL = {'succeeded', 'partial', 'failed', 'cancelled', 'interrupted'}


def total_tokens(usage):
    if not isinstance(usage, dict):
        return None
    total = usage.get('total_tokens')
    if type(total) is int and total >= 0:
        return total
    parts = (usage.get('input_tokens'), usage.get('output_tokens'))
    return sum(parts) if all(type(n) is int and n >= 0 for n in parts) else None


def run_info(run):
    return {'id': run.id, 'user_id': run.user_id, 'conversation_id': run.conversation_id, 'status': run.status,
            'model_name': run.model_name, 'prompt_version': run.prompt_version, 'trace_id': run.trace_id,
            'error_code': run.error_code, 'duration_ms': run.duration_ms, 'created_at': run.created_at,
            'total_tokens': total_tokens(run.token_usage)}


def run_page(db, page, page_size, *, owner_id):
    query = select(AgentRun)
    if owner_id is not None:
        query = query.where(AgentRun.user_id == owner_id)
    total = db.scalar(query.with_only_columns(func.count(AgentRun.id)))
    query = query.order_by(AgentRun.created_at.desc(), AgentRun.id.desc()).offset((page - 1) * page_size).limit(page_size)
    if owner_id is None:
        rows = db.execute(query.add_columns(User.username).outerjoin(User, User.id == AgentRun.user_id)).all()
        items = [dict(run_info(run), username=name) for run, name in rows]
    else:
        items = [run_info(run) for run in db.scalars(query)]

    # Never pass ORM objects to worker threads or wait for an entire Langfuse outage.
    pending = {}
    for item in items:
        item.update(total_cost_usd=None, cost_available=False)
        if item['trace_id'] and item['status'] in _FINAL:
            pending[_cost_pool.submit(trace_summary, item['trace_id'], item['duration_ms'])] = item
    done, late = wait(pending, timeout=3)
    for future in late:
        future.cancel()
    for future in done:
        if future.exception() is not None:
            continue
        summary = future.result()
        if summary['cost_available'] and summary['generation_count']:
            pending[future].update(total_cost_usd=summary['total_cost_usd'], cost_available=True)
    return {'items': items, 'page': page, 'page_size': page_size, 'total': total,
            'usd_to_cny_rate': settings.usd_to_cny_rate}


def trace_detail(run, cursor):
    result = (fetch_trace(run.trace_id, cursor) if run.trace_id else
              {'status': 'unavailable', 'items': [], 'cursor': None, 'updated_at': None})
    summary_trace_id = run.trace_id if result['status'] == 'available' else None
    return {**result, 'summary': trace_summary(summary_trace_id, run.duration_ms)}
