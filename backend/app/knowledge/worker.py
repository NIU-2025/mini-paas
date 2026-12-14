"""Run independently with python -m app.knowledge.worker."""
import logging
import multiprocessing
import sys
import time
from threading import Event, Thread, Timer
import os

from app.core.config import settings
from .embedding_client import EmbeddingClient
from .errors import LeaseLost
from .ingestion_service import Ingestion
from .job_queue import claim, heartbeat, reconcile_switch
from .qdrant_store import QdrantStore

log = logging.getLogger(__name__)


def renew(lease, stop):
    while not stop.wait(settings.knowledge_lease_seconds / 3):
        try:
            if not heartbeat(lease):
                return
        except Exception as exc:
            log.warning('Heartbeat %s failed (%s)', lease.id, type(exc).__name__)


def consume():
    logging.basicConfig(level=logging.WARNING)
    store = QdrantStore(settings)
    embedding = EmbeddingClient(settings)
    while True:
        try:
            reconcile_switch(store)
            lease = claim()
            if not lease:
                time.sleep(2)
                continue
            stop = Event()
            thread = Thread(target=renew, args=(lease, stop), daemon=True)
            thread.start()
            # Restart a worker blocked in native parsing and let the lease expire.
            watchdog = Timer(settings.knowledge_job_timeout_seconds, os._exit, args=(124,))
            watchdog.daemon = True
            watchdog.start()
            try:
                Ingestion(lease, embedding, store).run()
            finally:
                watchdog.cancel()
                stop.set()
                thread.join(timeout=2)
        except LeaseLost:
            log.warning('Lease expired for job %s', lease.id)
        except Exception as exc:
            log.error('Worker interrupted (%s)', type(exc).__name__)
            time.sleep(5)


if __name__ == '__main__':
    if sys.argv[1:] == ['--init']:
        from app.db.session import SessionLocal
        from .maintenance import register
        with SessionLocal.begin() as db:
            register(db, QdrantStore(settings))
        print('Knowledge collection ready')
    elif settings.knowledge_worker_concurrency == 1:
        consume()
    else:
        # Separate processes keep PDF rendering isolated.
        ctx = multiprocessing.get_context('spawn')
        children = [ctx.Process(target=consume, daemon=True) for _ in range(settings.knowledge_worker_concurrency)]
        for child in children:
            child.start()
        while all(child.is_alive() for child in children):
            time.sleep(2)
        sys.exit(1)
