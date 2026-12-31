"""Read local run statistics and authorized trace details."""
from datetime import datetime, timedelta, timezone
from math import ceil

from sqlalchemy import case, func, select

from app.agent.accounting import identifier, number
from app.agent.remote_trace import fetch_trace
from app.models import User
from app.models.agent import (AgentModelCall as Call, AgentRun as Run, AgentToolExecution as Tool,
                              AgentTraceStep as Step, OperationAudit as Audit)
from app.services.monitoring.log_sanitizer import redact

FINAL = ('succeeded', 'partial', 'failed', 'cancelled', 'interrupted')
FIELDS = ('input_tokens', 'output_tokens', 'total_tokens')


def utc(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def window(owner_id, days, scope, until):
    end = utc(until or datetime.now(timezone.utc))
    start = end - timedelta(days=days) if scope != 'all' else None
    conditions = [Run.created_at < end]
    if start:
        conditions.append(Run.created_at >= start)
    if owner_id is not None:
        conditions.append(Run.user_id == owner_id)
    return conditions, dict(since=start, until=end, period_days=days if start else None)


def _blank():
    return dict(input_tokens=None, output_tokens=None, total_tokens=None, calls=0, available_calls=0,
                missing_calls=0, complete_calls=0, legacy_runs=0, legacy_available=0, units={})


def _add(item, fields):
    for key in FIELDS:
        if fields.get(key) is not None:
            item[key] = (item[key] or 0) + int(fields[key])


def _coverage(item, active):
    item['missing_calls'] = item['calls'] - item['available_calls']
    if not item['calls'] and not item['legacy_runs']:
        completeness = 'not_applicable'
    elif not item['available_calls'] and not item['legacy_available']:
        completeness = 'unavailable'
    elif active or item['legacy_runs'] or item['complete_calls'] < item['calls']:
        completeness = 'partial'
    else:
        completeness = 'complete'
    item['completeness'] = completeness


def _count(condition):
    return func.count(case((condition, 1)))


def usage(db, conditions, *, runs=None, active=False):
    """One grouped query for the whole selection or for a page of runs."""
    grouped = runs is not None
    result = {key: {'llm': _blank(), 'reranker': _blank()} for key in
              ([r.id for r in runs] if grouped else [None])}
    if not result:
        return result
    if grouped:
        conditions = [Run.id.in_(result)]
    groups = [Call.model_kind, Call.unit]
    if grouped:
        groups.append(Call.run_id)
    query = (select(*groups, func.count().label('calls'),
                    _count(Call.usage_completeness == 'complete').label('complete_calls'),
                    _count(Call.usage_source != 'missing').label('available_calls'),
                    func.sum(Call.quantity).label('quantity'),
                    *(func.sum(getattr(Call, k)).label(k) for k in FIELDS))
             .select_from(Call).join(Run, (Call.run_id == Run.id) & (Call.user_id == Run.user_id))
             .where(*conditions, Call.model_kind.in_(('llm', 'reranker'))).group_by(*groups))
    for row in db.execute(query).mappings():
        item = result[row.get('run_id')][row['model_kind']]
        for key in ('calls', 'complete_calls', 'available_calls'):
            item[key] += row[key]
        _add(item, row)
        if row['unit'] in ('search_units', 'requests', 'documents') and row['quantity'] is not None:
            item['units'][row['unit']] = int(row['quantity'])

    if grouped:
        legacy = [r for r in runs if not r.accounting_version and not any(x['calls'] for x in result[r.id].values())]
    else:
        has_calls = select(Call.id).where(Call.run_id == Run.id, Call.user_id == Run.user_id).exists()
        legacy = db.execute(select(Run.id, Run.token_usage).where(*conditions, Run.accounting_version == 0,
                            ~has_calls).execution_options(yield_per=500))
    for row in legacy:
        item = result[row.id if grouped else None]['llm']
        item['legacy_runs'] += 1
        if isinstance(row.token_usage, dict):
            values = {k: number(row.token_usage.get(k)) for k in FIELDS}
            item['legacy_available'] += int(any(v is not None for v in values.values()))
            _add(item, values)
    running = {r.id for r in runs if r.status not in FINAL or r.accounting_incomplete} if grouped else set()
    for key, entry in result.items():
        for item in entry.values():
            _coverage(item, active or key in running)
        entry['legacy_runs'] = entry['llm']['legacy_runs']
        if grouped:
            entry['accounting_source'] = 'legacy' if entry['legacy_runs'] else 'new_ledger'
    return result if grouped else result[None]


def metrics(db, owner_id, days, scope, until):
    conditions, limits = window(owner_id, days, scope, until)
    duration = case((Run.duration_ms >= 0, Run.duration_ms))
    counts = dict(db.execute(select(func.count(Run.id).label('runs'),
        _count(Run.accounting_incomplete.is_(True)).label('incomplete_runs'),
        *(_count(Run.status == status).label(status) for status in FINAL),
        func.avg(duration).label('average_duration_ms'), func.count(duration).label('duration_samples'))
        .where(*conditions)).mappings().one())
    counts['completed_count'] = sum(counts[s] for s in ('succeeded', 'partial', 'failed'))
    counts['active_runs'] = counts['runs'] - sum(counts[s] for s in FINAL)
    samples = counts['duration_samples']
    counts['p95_duration_ms'] = None
    if samples >= 20:
        counts['p95_duration_ms'] = db.scalar(select(Run.duration_ms).where(*conditions, Run.duration_ms >= 0)
            .order_by(Run.duration_ms).offset(ceil(samples * .95) - 1).limit(1))
    executed = (Tool.authorization_status == 'allowed') & Tool.execution_status.in_(('succeeded', 'failed', 'timed_out'))
    tools = db.execute(select(func.count().label('tool_calls'), _count(executed).label('tool_completed'),
        _count(executed & (Tool.execution_status == 'succeeded')).label('tool_succeeded'),
        _count(Tool.authorization_status == 'denied').label('tool_denied')).select_from(Tool)
        .join(Run, (Run.id == Tool.run_id) & (Run.user_id == Tool.user_id)).where(*conditions)).mappings().one()
    return {**limits, **counts, **tools, **usage(db, conditions, active=counts['active_runs'] + counts['incomplete_runs'] > 0)}


def run_info(run, summary):
    return dict(id=run.id, user_id=run.user_id, conversation_id=run.conversation_id, status=run.status,
                health_status=run.health_status or 'unknown', failure_step_id=run.failure_step_id,
                model_name=identifier(run.model_name), prompt_version=run.prompt_version, trace_id=run.trace_id,
                error_code=run.error_code, duration_ms=run.duration_ms, created_at=run.created_at,
                started_at=run.started_at, finished_at=run.finished_at, approval_wait_ms=run.approval_wait_ms,
                accounting_incomplete=run.accounting_incomplete, total_tokens=summary['llm']['total_tokens'], **summary)


def run_page(db, page, page_size, *, owner_id, days, scope, until, admin=False, health=None):
    conditions, limits = window(owner_id, days, scope, until)
    if health:
        conditions = [*conditions, func.coalesce(Run.health_status, 'unknown') == health]
    total = db.scalar(select(func.count(Run.id)).where(*conditions))
    query = select(Run).where(*conditions).order_by(Run.created_at.desc(), Run.id.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)
    if admin:
        rows = db.execute(query.add_columns(User.username).join(User, User.id == Run.user_id)).all()
    else:
        rows = [(r, None) for r in db.scalars(query)]
    summaries = usage(db, [], runs=[r for r, _ in rows])
    items = [dict(run_info(r, summaries[r.id]), **({'username': name} if admin else {})) for r, name in rows]
    return dict(items=items, page=page, page_size=page_size, total=total, **limits)


def _row(obj, run):
    data = {col.name: getattr(obj, col.name) for col in obj.__table__.columns if col.name != 'error_detail'}
    if data['status'] == 'started' and run.status in FINAL:
        data['status'] = 'unknown'
    return data


def local_detail(db, run, page, page_size, calls=False, *, viewer=None):
    model = Call if calls else Step
    query = select(model).where(model.run_id == run.id, model.user_id == run.user_id).order_by(model.started_at, model.id)
    offset = (page - 1) * page_size
    if calls:
        total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
        items = [_row(r, run) for r in db.scalars(query.offset(offset).limit(page_size))]
    else:
        items = [_row(r, run) for r in db.scalars(query)]
        init = next((s for s in items if s['stage_code'] == 'trace_init'), None)
        if init and run.started_at and init['started_at'] >= run.started_at:
            items.append(dict(id='start-' + run.id, stage_code='run_start', step_kind='stage',
                              started_at=run.started_at, finished_at=init['started_at'], status='succeeded',
                              duration_ms=round((init['started_at'] - run.started_at).total_seconds() * 1000)))
        by_tool = {s['tool_call_id']: s for s in items if s.get('tool_call_id')}
        for tool in db.scalars(select(Tool).where(Tool.run_id == run.id, Tool.user_id == run.user_id)):
            step = by_tool.get(tool.tool_call_id)
            if step is None:
                step = dict(id=f'tool-{tool.id}', step_kind='tool', stage_code='tool_dispatch',
                            started_at=tool.started_at, finished_at=tool.finished_at, duration_ms=tool.duration_ms,
                            status=tool.execution_status, error_code=tool.error_code, tool_call_id=tool.tool_call_id)
                items.append(step)
            step.update(tool_name=identifier(tool.tool_name), authorization_status=tool.authorization_status,
                        execution_status=tool.execution_status, operation_id=tool.operation_id,
                        result_summary=redact(tool.result_summary, 200) if tool.result_summary else None)
            if tool.tool_call_id:
                by_tool[tool.tool_call_id] = step
        for op in db.scalars(select(Audit).where(Audit.run_id == run.id, Audit.actor_user_id == run.user_id,
                                               Audit.source == 'agent', Audit.approval_status != 'not_required')):
            end = op.decision_at or op.approved_at
            if not end and op.approval_status in ('cancelled', 'expired'):
                end = op.finished_at
            duration = int((end - op.created_at).total_seconds()*1000) if end and end >= op.created_at else None
            items.append(dict(id='approval-'+op.operation_id, parent_step_id=by_tool.get(op.tool_call_id, {}).get('id'),
                              stage_code='approval_wait', step_kind='approval', status=op.approval_status,
                              started_at=op.created_at, finished_at=end, duration_ms=duration))
        items.sort(key=lambda item: (item['started_at'], item['id']))
        total = len(items)
        from .retrieval_view import present
        snapshots = items
        items = items[offset:offset + page_size]
    summary = usage(db, [], runs=[run])[run.id]
    info = run_info(run, summary)
    if not calls:
        present(db, viewer, items, snapshots)
    return dict(items=items, total=total, page=page, page_size=page_size, run=info)


def trace_target(db, run):
    ids = list(dict.fromkeys(i for i in [run.trace_id, *(getattr(run, 'trace_ids', None) or [])] if identifier(i)))
    db.close()
    return ids
