"""Re-authorize local snapshots before any step leaves the server."""
from sqlalchemy import select, tuple_

from app.knowledge.identity import identity
from app.knowledge.permission_service import visible
from app.knowledge.platform_index import active_config, control
from app.models.knowledge import KnowledgeVersion as V, KnowledgeDocument as D, KnowledgeChunk as C
from . import retrieval_details as rag


def documents(db, viewer, keys):
    if not keys:
        return {}
    if not viewer or getattr(viewer, 'status', None) != 'active':
        return {}
    cfg = active_config(db, control(db))
    query = (visible(viewer).with_only_columns(C.chunk_uid, D.id, V.id, D.title, V.version_number, C.chunk_index)
             .select_from(D).join(V, V.id == D.current_version_id).join(C, C.version_id == V.id)
             .where(V.document_id == D.id, C.document_id == D.id, V.status == 'active',
                    V.embedding_identity == identity(cfg), V.index_generation == cfg.qdrant_collection,
                    C.parse_status == 'succeeded', C.embedding_status == 'succeeded', C.index_status == 'succeeded'))
    found = {}
    keys = list(keys)
    for start in range(0, len(keys), 250):
        batch = query.where(tuple_(C.chunk_uid, D.id, V.id).in_(keys[start:start+250]))
        for uid, doc, ver, title, number, index in db.execute(batch):
            found[uid, doc, ver] = dict(title=title, version_number=number, chunk_index=index)
    return found


def present(db, viewer, page, snapshots):
    # Inspect siblings too: a hidden lane candidate can leak via RRF or via
    # the pre-rerank position even if that sibling is on a different page.
    checked = {}
    for step in snapshots:
        try:
            data = rag.clean(step['stage_code'], step.get('details'))
            if data:
                checked[step['id']] = data
        except Exception:
            rag.log.warning('Invalid retrieval snapshot')
    groups = {checked[s['id']].get('search_id') for s in page if s['id'] in checked}
    relevant = [d for d in checked.values() if d.get('search_id') in groups]
    keys = {rag.key(c) for d in relevant for c in d.get('candidates', [])}
    try:
        allowed = documents(db, viewer, keys)
    except Exception:
        rag.log.warning('Cannot verify current document access')
        allowed = {}
    restricted = {d.get('search_id') for d in relevant
                  if d.get('unverified') or (d.get('truncated') and not d.get('scope_covered'))
                  or any(rag.key(c) not in allowed for c in d.get('candidates', []))}
    incomplete = {d.get('search_id') for d in relevant if d.get('truncated')}
    for step in page:
        raw = step.pop('details', None)
        data = checked.get(step['id'])
        if not data:
            step['details'] = None
            if step['stage_code'] in rag.FIELDS:
                step['details_state'] = 'legacy' if raw is None else 'unavailable'
            continue
        data.pop('unverified', None)
        data.pop('scope_covered', None)
        sid = data.get('search_id')
        rows = [dict(row, **allowed[rag.key(row)]) for row in data.get('candidates', []) if rag.key(row) in allowed]
        if sid in restricted:
            data = {k: v for k, v in data.items() if k in ('schema_version','stage','search_id','top_k','threshold')}
            rows = [dict(rag.candidate(rag.key(row)), **allowed[rag.key(row)], visible_index=i)
                    for i, row in enumerate(rows, 1)]
            data.update(candidates=rows, visible_count=len(rows))
            state = 'partial'
        else:
            if 'candidates' in data:
                data['candidates'] = rows
            state = 'truncated' if data.get('truncated') else 'available'
            if sid in incomplete:
                # The unrecorded tail cannot be re-authorized. Suppress cross-lane positions.
                for row in rows:
                    for name in ('dense_rank','bm25_rank','before_rank','rrf_score'):
                        row.pop(name, None)
        step.update(details=data, details_state=state)
