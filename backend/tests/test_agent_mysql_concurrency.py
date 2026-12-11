import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from sqlalchemy import delete, func, select
from app.agent.runs import begin_run, RunConflict
from app.db.session import SessionLocal
from app.models import User
from app.models.agent import AgentConversation, AgentRun


@unittest.skipUnless(os.environ.get('MINI_PAAS_MYSQL_TESTS') == '1', 'requires migrated local MySQL')
class AgentConcurrencyTests(unittest.TestCase):
    def test_two_requests_in_one_conversation_have_only_one_active_run(self):
        name = 'agent-concurrency-' + secrets.token_hex(8)
        user_id = None
        try:
            with SessionLocal() as db:
                user = User(username=name, email=name + '@example.com', password_hash='test', status='active',
                            namespace_name=name, namespace_status='ready')
                db.add(user); db.flush(); user_id = user.id
                conversation_id = secrets.token_hex(16)
                db.add(AgentConversation(id=conversation_id, user_id=user_id, title='test', status='active'))
                db.commit()
            barrier = Barrier(2)
            def submit():
                with SessionLocal() as db:
                    barrier.wait(timeout=10)
                    try:
                        _, created = begin_run(db, user_id, conversation_id, secrets.token_hex(16), 'hello', 'test', 'v')
                        return 'created' if created else 'duplicate'
                    except RunConflict:
                        db.rollback()
                        return 'conflict'
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(submit) for _ in range(2)]
                results = [future.result(timeout=20) for future in futures]
            self.assertCountEqual(results, ['created', 'conflict'])
            with SessionLocal() as db:
                self.assertEqual(db.scalar(select(func.count()).select_from(AgentRun).where(AgentRun.user_id == user_id)), 1)
        finally:
            if user_id is not None:
                with SessionLocal() as db:
                    db.execute(delete(User).where(User.id == user_id, User.username == name)); db.commit()
