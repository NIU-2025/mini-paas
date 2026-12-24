"""Maintenance requires explicit admin identity and an offline maintenance window for index changes."""
import argparse
import re
from datetime import datetime, timedelta
import heapq
from pathlib import Path
from shutil import disk_usage

from sqlalchemy import select, func, update

from app.core.config import settings as cfg
from app.db.session import SessionLocal
from app.models import User
from app.models.knowledge import KnowledgeDocument as D, KnowledgeVersion as V, KnowledgeChunk as C
from app.models.knowledge import KnowledgeJob as J, KnowledgeIndex, KnowledgeAudit, utcnow
from .permission_service import admin
from .embedding_client import EmbeddingClient
from .identity import identity, check_index
from .qdrant_store import QdrantStore


def require_idle(db):
    if db.scalar(select(J.id).where((J.status.not_in(('succeeded','failed','cancelled'))) |
                                     J.sync_pending.is_(True)).limit(1)):
        raise ValueError('Wait for ingestion and sync jobs to finish')


def register(db, store, adopt=False):
    if not (cfg.embedding_api_base_url and cfg.embedding_model and cfg.embedding_dimensions):
        raise ValueError('Missing embedding model configuration')
    row = db.scalar(select(KnowledgeIndex).where(KnowledgeIndex.collection_name==store.name).with_for_update())
    if row:
        check_index(db)
        if adopt:
            from .generation_verification import verify_generation
            require_idle(db)
            verify_generation(db, store)
        else:
            store.ensure(create=False)
        return
    require_idle(db)
    exists = store.client.collection_exists(store.name)
    if adopt and not exists:
        raise ValueError('Cannot adopt a missing collection')
    has_data = db.scalar(select(D.id).where(D.current_version_id.is_not(None), D.deleted_at.is_(None)).limit(1))
    if has_data and not exists:
        raise ValueError('Existing documents need a rebuild')
    if has_data or (exists and store.client.count(store.name, exact=True).count):
        if not adopt:
            raise ValueError('Confirm original provider and model with adopt before using legacy points')
        store.search_schema()
        # Adopt only after verifying each retained version's exact vector
        # payload, owner/scope, current flag, dimensions and index schema.
        # This command still requires the documented offline write window.
        from .generation_verification import verify_generation
        verify_generation(db, store)
        for version in db.scalars(select(V).join(D).where(D.deleted_at.is_(None), V.status.in_(('active','superseded')))):
            if (version.embedding_model!=cfg.embedding_model or version.embedding_dimension!=cfg.embedding_dimensions
                    or version.embedding_identity not in (None, identity()) or version.index_generation not in (None,store.name)
                    or store.count(version.id)!=version.chunk_count):
                raise ValueError('Legacy versions incompatible, rebuild in a new collection')
            version.embedding_identity, version.index_generation = identity(), store.name
    store.ensure()
    db.add(KnowledgeIndex(collection_name=store.name, identity=identity(), ready=True))


def rebuild(db, target):
    require_idle(db)
    if not re.fullmatch('[a-zA-Z0-9_-]{1,128}', target) or target==cfg.qdrant_collection:
        raise ValueError('Specify a different collection')
    config = cfg.model_copy(update={'qdrant_collection':target})
    store = QdrantStore(config)
    index = db.scalar(select(KnowledgeIndex).where(KnowledgeIndex.collection_name==target))
    if not index:
        if store.client.collection_exists(target):
            raise ValueError('Refusing to overwrite existing collection')
        index = KnowledgeIndex(collection_name=target, identity=identity(), ready=False)
        db.add(index)
        db.commit()
    if index.ready or index.identity!=identity():
        raise ValueError('Incompatible generation')
    store.ensure()
    embed = EmbeddingClient(cfg)
    size = cfg.embedding_batch_size
    query = select(D,V).join(V,V.document_id==D.id).where(D.deleted_at.is_(None), V.status.in_(('active','superseded')))
    for doc, version in db.execute(query):
        query_chunks = select(C).where(C.version_id==version.id,C.document_id==doc.id)
        if not version.chunk_count or db.scalar(query_chunks.with_only_columns(func.count(C.id)))!=version.chunk_count:
            raise ValueError('Chunk count mismatch')
        for start in range(0,version.chunk_count,size):
            rows = db.scalars(query_chunks.order_by(C.chunk_index).offset(start).limit(size)).all()
            store.upsert(doc, rows, embed.embed([r.content for r in rows]))
            store.verify(doc, rows)
        if store.count(version.id)!=version.chunk_count:
            raise ValueError('Point count mismatch')
        store.mark(version.id, version.id==doc.current_version_id)
    index.ready = True


def switch(db):
    require_idle(db)
    check_index(db)
    store = QdrantStore(cfg)
    if not store.search_schema():
        raise ValueError('BM25 unavailable')
    for doc, version in db.execute(select(D,V).join(V,V.document_id==D.id)
                                  .where(D.deleted_at.is_(None), V.status.in_(('active','superseded')))):
        if store.count(version.id)!=version.chunk_count:
            raise ValueError('Incomplete index')
        current = doc.current_version_id==version.id
        for start in range(0,version.chunk_count,32):
            rows = db.scalars(select(C).where(C.version_id==version.id).order_by(C.chunk_index).offset(start).limit(32)).all()
            store.verify(doc, rows, current=current)
        version.embedding_identity, version.index_generation = identity(), store.name
        version.embedding_model, version.embedding_dimension = cfg.embedding_model, cfg.embedding_dimensions
        db.execute(update(C).where(C.version_id==version.id).values(index_status='succeeded',embedding_status='succeeded'))


def inspect(db, store, args):
    check_index(db, store.config)
    root = Path(cfg.knowledge_storage_path)
    threshold = utcnow()-timedelta(hours=24)
    candidates = []
    for path in heapq.nsmallest(args.limit, (p for p in root.iterdir() if p.name>args.after_file),key=lambda p:p.name):
        if (path.is_symlink() or not path.is_file() or
                not re.fullmatch(r'[0-9a-f]{32}\.(part|txt|pdf|md|png|jpg|jpeg|docx|pptx|xlsx)',path.name)):
            continue
        candidates.append(path)
    files = [p.name for p in candidates if datetime.utcfromtimestamp(p.stat().st_mtime)<threshold and
             not db.scalar(select(V.id).where(V.storage_key==p.name))]
    rows, cursor = store.client.scroll(store.name, limit=args.limit, offset=args.after_point,
                                        with_payload=['version_id','doc_id','chunk_id'],with_vectors=False)
    points = []
    for row in rows:
        data = row.payload or {}
        if (data.get('chunk_id')==str(row.id) and type(data.get('version_id')) is int
                and type(data.get('doc_id')) is int and not db.get(D,data['doc_id'])
                and not db.get(V,data['version_id']) and not db.scalar(select(C.id).where(C.chunk_uid==str(row.id)))):
            points.append(str(row.id))
    report = dict(files=files, points=points, collection=store.name, next_point=cursor,
                  next_file=max([p.name for p in candidates],default=None))
    if args.apply_scan:
        require_idle(db)
        scan = db.get(KnowledgeAudit,args.apply_scan)
        if not scan or scan.action!='scan' or scan.created_at>threshold or scan.details['collection']!=store.name:
            raise ValueError('Requires a matching dry run at least 24 hours old')
        files = sorted(set(files).intersection(scan.details['files']))
        points = sorted(set(points).intersection(scan.details['points']))
        for name in files:
            (root/name).unlink(missing_ok=True)
        if points:
            store.client.delete(store.name, points_selector=points, wait=True)
        report.update(files=files,points=points)
    usage = disk_usage(root)
    report.update(free_bytes=usage.free, low_space=usage.free < usage.total*0.2)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['adopt','scan','rebuild','switch','check'])
    parser.add_argument('--actor',type=int,required=True)
    parser.add_argument('--target')
    parser.add_argument('--after-file',default='')
    parser.add_argument('--after-point')
    parser.add_argument('--limit',type=int,default=100,choices=range(1,501))
    parser.add_argument('--apply-scan',type=int)
    args = parser.parse_args()
    with SessionLocal.begin() as db:
        user = db.get(User,args.actor)
        if not user or user.status!='active' or not admin(user):
            raise PermissionError
    with SessionLocal() as db:
        from .platform_index import active_config, control
        state = control(db, exclusive=True)
        if state.job_id or (state.active_id and args.action not in ('check', 'scan')):
            raise ValueError('Managed index: use the model services page for migrations')
        config = active_config(db, state) if state.active_id else cfg
        store = QdrantStore(config)
        details = dict(collection=store.name, target=args.target)
        if args.action=='adopt':
            register(db,store,True)
        elif args.action=='rebuild':
            rebuild(db,args.target or '')
        elif args.action=='switch':
            switch(db)
        elif args.action=='check':
            check_index(db, config)
            details.update(bm25=store.search_schema(), points=store.client.count(store.name,exact=True).count)
        else:
            details = inspect(db,store,args)
        row = KnowledgeAudit(actor_id=args.actor,action='cleanup' if args.apply_scan else args.action,details=details)
        db.add(row)
        db.flush()
        print('audit_id',row.id,details)
        db.commit()


if __name__=='__main__':
    main()
