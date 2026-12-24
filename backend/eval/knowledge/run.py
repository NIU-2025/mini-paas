"""Run from backend with python -m eval.knowledge.run. Integration modes require an isolated fixture DB."""
import argparse
from datetime import date, datetime, timezone
from io import BytesIO
import json
from pathlib import Path
from statistics import mean
from math import ceil

ROOT = Path(__file__).parent
CORPUS = json.loads((ROOT/'documents.json').read_text(encoding='utf-8'))
CASES = [json.loads(line) for line in (ROOT/'cases.jsonl').read_text(encoding='utf-8').splitlines()]


def seed(db, users, upgrade):
    from fastapi import UploadFile
    from sqlalchemy import select
    from app.knowledge.document_service import upload
    from app.knowledge.reports.periods import utc, MONTH, PLATFORM_WEEK
    from app.knowledge.storage import save_generated_markdown
    from app.models.knowledge import KnowledgeDocument as D, ReportRun
    from app.knowledge.reports.service import publish
    for key, (actor, title, text, *old) in CORPUS.items():
        title = 'eval-v1-'+key
        existing = db.scalar(select(D).where(D.title==title))
        if upgrade and not old:
            continue
        if existing and not upgrade:
            continue
        if key=='weekly':
            run = ReportRun(report_type=PLATFORM_WEEK, scope_id=0, scope_type='platform',
                period_start=utc(date(2024,1,1)),period_end=utc(date(2024,1,8)),timezone='Asia/Shanghai',
                status='rendering', generation_attempt=1,attempt_count=1,max_attempts=1,
                report_data={'period':['2024-01-01','2024-01-08'],'report_type':PLATFORM_WEEK,
                             'facts':{},'instances':{},'quality':{'status':'partial'}})
            db.add(run)
            db.flush()
            publish(db,run,save_generated_markdown(title,text))
            db.get(D,run.document_id).title = title
            db.commit()
            continue
        if upgrade:
            from app.models.knowledge import KnowledgeVersion
            if not existing or not existing.current_version_id:
                raise ValueError('Wait for V1')
            if db.get(KnowledgeVersion,existing.current_version_id).version_number>1:
                continue
        content = '# '+CORPUS[key][1]+'\n'+(old[0] if old and not upgrade else text)
        upload(db,users[actor],UploadFile(BytesIO(content.encode()),filename=title+'.md'),
               doc_id=existing.id if upgrade else None,title=title)


def evaluate(db, users, cfg):
    from app.knowledge.platform_index import read_generation
    with read_generation() as snapshot:
        return evaluate_generation(db, users, snapshot)


def evaluate_generation(db, users, cfg):
    from app.knowledge.retriever import KnowledgeRetriever
    from app.knowledge.search_schema import AdminSearch, Search
    from app.models.knowledge import KnowledgeDocument as D, KnowledgeChunk as C, KnowledgeVersion as V
    from sqlalchemy import select
    import tiktoken
    tokenizer = tiktoken.get_encoding(cfg.knowledge_tokenizer)
    mapping = {}
    for key in CORPUS:
        doc = db.scalars(select(D).where(D.title=='eval-v1-'+key)).one()
        if not doc.current_version_id or db.get(V,doc.current_version_id).version_number != (2 if key=='version' else 1):
            raise ValueError('Fixture versions not ready')
        uid = db.scalar(select(C.chunk_uid).where(C.version_id==doc.current_version_id,C.chunk_index==0))
        mapping[key] = (doc.id,doc.current_version_id,uid)
    output = dict(dataset='v1', environment='integration', network=True, cache=False, model=cfg.embedding_model,
                  revision=cfg.embedding_revision, reranker=cfg.reranker_model, collection=cfg.qdrant_collection,
                  thresholds={'dense': cfg.knowledge_dense_score_threshold, 'bm25': cfg.knowledge_bm25_score_threshold},
                  timestamp=datetime.now(timezone.utc).isoformat(), groups={})
    for mode in ('dense','bm25','hybrid'):
        results = []
        for case in CASES:
            actor = case['actor_fixture']
            filters = dict(case['filters'])
            if 'doc_id' in filters:
                filters['doc_id'] = mapping[filters['doc_id']][0]
            if 'target_user_id' in filters:
                filters['target_user_id'] = users[filters['target_user_id']].id
            args = (AdminSearch if actor=='admin' else Search)(query=case['query'],**filters)
            retriever = KnowledgeRetriever(db, users[actor], config=cfg)
            result = retriever.search(args,mode,evaluation=True)
            wanted = {mapping[k][2] for k in case['relevant_doc_ids']}
            found = [h['chunk_uid'] for h in retriever.candidates[:20]]
            final = [h['chunk_uid'] for h in result['hits'][:6]]
            allowed = {ids for key, ids in mapping.items() if actor=='admin' or CORPUS[key][0]==actor}
            leaks = sum((h['doc_id'], h['version_id'], h['chunk_uid']) not in allowed
                        for h in retriever.candidates + result['hits'])
            rank = next((i for i, v in enumerate(found,1) if v in wanted),None)
            results.append(dict(case=case['case_id'], recall20=len(wanted.intersection(found))/max(1,len(wanted)),
                mrr20=1/rank if rank else 0, precision6=len(wanted.intersection(final))/6,
                hit6=int(bool(wanted.intersection(final))), negative=not wanted, false_hit=int(not wanted and bool(final)),
                leaks=leaks, ms=result.get('duration_ms',0), timings=retriever.timings, status=result['status'],
                rerank=result['rerank_status'], channels=result.get('channel_stats', {}),
                candidate_count=result.get('candidate_count', 0), requests=retriever.requests, errors=retriever.errors,
                tokens=len(tokenizer.encode_ordinary(case['query'])) + (sum(len(tokenizer.encode_ordinary(h['content']))
                       for h in retriever.candidates) if 'reranker' in retriever.timings else 0)))
        latency = sorted(r['ms'] for r in results)
        summary = {k: mean(r[k] for r in results if not r['negative']) for k in ('recall20','mrr20','precision6','hit6')}
        summary.update({k:sum(r[k] for r in results) for k in ('leaks','false_hit','requests','errors','tokens')})
        summary.update(p50=latency[ceil(len(results)*.5)-1],p95=latency[ceil(len(results)*.95)-1],
                       error_rate=summary['errors']/max(1,summary['requests']))
        output['groups'][mode] = dict(summary=summary,cases=results)
    Path('knowledge-results.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
    Path('knowledge-results.md').write_text('# 检索回归\n\n'+'\n\n'.join(
        '## '+key+'\n\n'+str(value['summary']) for key,value in output['groups'].items()),encoding='utf-8')
    if any(g['summary']['leaks'] for g in output['groups'].values()):
        raise SystemExit('Leak detected')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['check','seed','upgrade','run'])
    parser.add_argument('--actors',nargs=3,type=int)
    opts = parser.parse_args()
    if opts.action=='check':
        assert len(CASES)>=20 and len({c['case_id'] for c in CASES})==len(CASES)
        for case in CASES:
            assert set(case['relevant_doc_ids'])<=CORPUS.keys()
            assert case['expect_no_answer']==(not case['relevant_doc_ids'])
        print(len(CASES),'offline fixtures checked')
    else:
        from app.core.config import settings
        from app.db.session import SessionLocal
        from app.models import User
        from app.knowledge.permission_service import admin
        if not (settings.db_name.endswith('_eval') and settings.qdrant_collection.endswith('_eval')
                and settings.knowledge_storage_path.endswith('_eval') and opts.actors and len(set(opts.actors))==3):
            raise SystemExit('Requires isolated _eval DB, directory, collection and three actor IDs')
        with SessionLocal() as db:
            users = dict(zip(('A','B','admin'),[db.get(User,i) for i in opts.actors]))
            if any(u.status!='active' or admin(u)!=(key=='admin') for key,u in users.items()):
                raise SystemExit('Invalid roles')
            if opts.action=='run':
                evaluate(db, users, settings)
            else:
                seed(db, users, opts.action=='upgrade')
