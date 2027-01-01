"""Run-local links between tool steps, renumbered citations and prepared messages."""
import json
from functools import wraps
from langchain_core.messages import ToolMessage
from . import retrieval_details as rag


def best_effort(method):
    @wraps(method)
    def safe(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except Exception:
            rag.log.warning('Evidence telemetry omitted')
    return safe


class EvidenceTrace:
    def __init__(self, stages):
        self.stages = stages
        self.pending = {}
        self.groups = {}
        self.origins = {}
        self.done = set()
        self.attempted = False

    @best_effort
    def start(self, result, step):
        if step.context:
            self.pending.setdefault(id(result), []).append(step.id)
            self.groups[step.id] = None

    @best_effort
    def packed(self, result, data, had_hits):
        if id(result) not in self.pending:
            return
        sid = self.pending[id(result)].pop(0)
        rows = data['hits']
        for row in rows:
            self.origins[(row['source_id'], rag.key(row))] = sid
        state = 'ok' if rows else ('budget_exhausted' if had_hits else data.get('status', 'empty'))
        self.write('tool_pack', sid, rows, state)

    def write(self, name, sid, rows, state):
        with self.stages.measure(name) as step:
            step.kind = 'retrieval'
            if state in ('skipped', 'not_sent'):
                step.status = 'skipped'
            elif state in ('failed', 'unavailable', 'forbidden'):
                step.status = 'failed'
            elif state in ('budget_exhausted', 'unknown'):
                step.status = 'warning'
            if state in ('unknown', 'failed', 'skipped', 'not_sent', 'unavailable', 'forbidden'):
                rag.record(step, search_id=sid, state=state)
            else:
                rag.hits(step, rows, search_id=sid, state=state)
        self.done.add((name, sid))

    @best_effort
    def snapshot(self, stage, rows, state='ok'):
        if not self.groups:
            return
        buckets = {sid: [] for sid in self.groups}
        for row in rows:
            sid = self.origins.get((row.get('source_id'), rag.key(row)))
            if sid in buckets:
                buckets[sid].append(row)
        for sid, items in buckets.items():
            if (stage, sid) not in self.done:
                self.write(stage, sid, items, state if items or state != 'ok' else 'empty')

    @best_effort
    def prepared(self, messages, call):
        if not self.groups:
            return
        self.attempted = True
        rows = []
        for message in messages:
            if isinstance(message, ToolMessage) and message.name == 'search_knowledge':
                for hit in (json.loads(message.content).get('data') or {}).get('hits', []):
                    rows.append(rag.candidate(rag.key(hit), source_id=hit['source_id']))
        call.on_evidence_sent = lambda: self.snapshot('sent_sources', rows)

    @best_effort
    def finish(self, status, sources):
        if not self.groups:
            return
        for sid in self.groups:
            if ('tool_pack', sid) not in self.done:
                self.write('tool_pack', sid, [], 'skipped')
        for stage in ('selection_budget', 'selected_sources', 'answer_budget'):
            self.snapshot(stage, [], 'skipped')
        self.snapshot('sent_sources', [], 'unknown' if self.attempted else 'not_sent')
        if status in ('succeeded','partial'):
            self.snapshot('cited_sources', sources)
        else:
            self.snapshot('cited_sources', [], 'unknown')
