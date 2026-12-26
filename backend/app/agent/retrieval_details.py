"""Local-only retrieval telemetry. Never add these records to tool results."""
import json
import logging
import math
import re
from contextvars import ContextVar
from itertools import islice

log = logging.getLogger(__name__)
current = ContextVar('retrieval_step', default=None)
search = ContextVar('retrieval_search', default=None)
ranking = ContextVar('retrieval_ranking', default=None)
LIMIT = 20
CHANNEL = ('top_k threshold returned_count accepted_count', 'accepted_rank score')
FIELDS = {
    'dense_search': CHANNEL, 'bm25_search': CHANNEL,
    'rank_fusion': ('input_count unique_count top_k', 'dense_rank bm25_rank rrf_score fusion_rank'),
    'retrieval_auth': ('', 'rank'),
    'reranker': ('input_count output_count model', 'before_rank after_rank relevance_score'),
    'evidence_selection': ('authorized_count top_k', 'rank'),
    **{name: ('', 'source_id') for name in (
        'initial_pack', 'tool_pack', 'selection_budget', 'selected_sources', 'answer_budget',
        'sent_sources', 'cited_sources')},
}
STATES = {'ok', 'single_channel', 'not_configured', 'unavailable', 'skipped', 'empty',
          'budget_exhausted', 'unknown', 'failed', 'not_sent', 'no_match', 'no_data', 'forbidden'}


def key(row):
    return row['chunk_uid'], row['doc_id'], row['version_id']


def candidate(identity, **values):
    uid, doc, version = identity
    return dict(chunk_uid=uid, doc_id=doc, version_id=version, **values)


def number(value):
    return type(value) is int and 0 <= value < 2**53


def fields(data, names):
    result = {}
    for name in names.split():
        value = data.get(name)
        if value is None:
            continue
        if name == 'source_id':
            valid = isinstance(value, str) and re.fullmatch(r'K[1-9]\d{0,8}', value)
        elif name == 'model':
            valid = isinstance(value, str) and re.fullmatch(r'[\w./-]{1,120}', value) and not value.startswith('sk-')
        elif name.endswith('score') or name == 'threshold':
            valid = type(value) in (int, float) and math.isfinite(value)
        else:
            valid = number(value) and (value > 0 or not name.endswith('rank'))
        if valid:
            result[name] = value
    return result


def clean(stage, data):
    if (stage not in FIELDS or not isinstance(data, dict) or type(data.get('schema_version')) is not int
            or data['schema_version'] != 1 or data.get('stage') != stage):
        return None
    metrics, columns = FIELDS[stage]
    out = dict(schema_version=1, stage=stage, **fields(data, metrics))
    if data.get('state') in STATES:
        out['state'] = data['state']
    sid = data.get('search_id')
    if isinstance(sid, str) and re.fullmatch('[0-9a-f-]{36}', sid):
        out['search_id'] = sid
    total = data.get('total_count')
    if not number(total):
        return out
    rows = []
    for row in islice(data.get('candidates', ()), min(total, LIMIT)):
        uid, doc, version = key(row)
        if not (isinstance(uid, str) and re.fullmatch(r'[\w-]{1,64}', uid)
                and number(doc) and number(version) and doc and version):
            continue
        rows.append(candidate((uid, doc, version), **fields(row, columns)))
    if total > LIMIT and stage in ('dense_search', 'bm25_search') and data.get('scope_covered') is True:
        out['scope_covered'] = True
    if len(rows) < min(total, LIMIT):
        out['unverified'] = True
    while True:
        out.update(total_count=total, recorded_count=len(rows), truncated=len(rows) < total, candidates=rows)
        if len(json.dumps(out, allow_nan=False).encode()) <= 32768:
            return out
        rows.pop()


def record(step, rows=None, *, state='ok', search_id=None, total=None, **metrics):
    if not step or not step.context:
        return
    try:
        data = dict(schema_version=1, stage=step.stage, state=state, search_id=search_id or search.get(), **metrics)
        if rows is not None:
            data.update(total_count=len(rows) if total is None else total, candidates=rows)
        step.set_details(data)
    except Exception:
        log.warning('Retrieval telemetry unavailable')


def hits(step, items, **metrics):
    if not step or not step.context:
        return
    try:
        rows = [candidate(key(hit), rank=i, source_id=hit.get('source_id'))
                for i, hit in enumerate(items[:LIMIT], 1)]
        record(step, rows, total=len(items), **metrics)
    except Exception:
        log.warning('Retrieval hit telemetry unavailable')
