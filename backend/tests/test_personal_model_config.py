import base64
import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault('DB_PASSWORD', 'offline')
from app.api.auth_dependencies import authenticated_user
from app.api.personal_model_config import router
from app.core.config import settings
from app.core.model_credentials import CredentialCipher, CredentialError
from app.db.base import Base
from app.db.dependencies import get_db
from app.models import User
from app.models.model_service import PersonalModelCurrent, PersonalModelVersion, AgentModelBinding
from app.models.agent import AgentRun
from app.services.agent_model_binding import bind_run, resolve_run_model
from app.services.personal_model_config import resolve_version, ModelConfigError


class PersonalModelConfigTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine,tables=[User.__table__,PersonalModelVersion.__table__,PersonalModelCurrent.__table__,
                                               AgentRun.__table__,AgentModelBinding.__table__])
        self.sessions = sessionmaker(engine)
        now=datetime(2026,1,1)
        with self.sessions.begin() as db:
            for uid in (1,2):
                db.add(User(id=uid,username=f'u{uid}',namespace_name=f'u{uid}',email=f'u{uid}@example.test',
                    password_hash='unused',status='active',created_at=now,updated_at=now))
        self.enterContext(patch.object(settings,'model_service_master_key',base64.urlsafe_b64encode(b'x'*32).decode()))
        self.user_id = 1
        app=FastAPI();app.include_router(router)
        def session():
            with self.sessions() as db: yield db
        app.dependency_overrides[get_db]=session
        app.dependency_overrides[authenticated_user]=lambda: SimpleNamespace(id=self.user_id,status='active')
        self.client=self.enterContext(TestClient(app))
        self.payload={'service_name':'my model','protocol':'openai_chat','endpoint':'https://api.example.com/v1',
                      'model_name':'model-a','max_output_tokens':1024,'enabled':True,
                      'key_action':'replace','api_key':'secret-for-user-one'}

    def test_encrypted_versioned_owner_scoped_key_and_revocation(self):
        response=self.client.put('/model-services/personal/llm',json=self.payload)
        self.assertEqual(response.status_code,200)
        self.assertNotIn('secret-for-user-one',response.text)
        self.assertTrue(response.json()['has_key'])
        with self.sessions() as db:
            first=db.scalar(select(PersonalModelVersion).where(PersonalModelVersion.user_id==1))
            self.assertNotIn('secret-for-user-one',first.credential_ciphertext)
            cipher=CredentialCipher(settings.model_service_master_key)
            with self.assertRaises(CredentialError):
                cipher.decrypt(first.credential_ciphertext,owner_id=2,kind='llm',version=first.version)
        update={**self.payload,'model_name':'model-b','key_action':'keep','api_key':''}
        response=self.client.put('/model-services/personal/llm',json=update)
        self.assertEqual(response.json()['version'],2)
        with self.sessions() as db:
            versions=db.scalars(select(PersonalModelVersion).where(PersonalModelVersion.user_id==1).order_by(PersonalModelVersion.version)).all()
            self.assertEqual([v.model_name for v in versions],['model-a','model-b'])
            self.assertTrue(all(v.revoked_at is None for v in versions))
            snapshot=resolve_version(db,1,'llm',versions[0].id)
            self.assertEqual(snapshot.api_key,'secret-for-user-one')
            self.assertNotIn('secret-for-user-one',repr(snapshot))
            with self.assertRaises(ModelConfigError): resolve_version(db,2,'llm',versions[0].id)
        self.user_id=2
        self.assertFalse(self.client.get('/model-services/personal').json()['llm']['configured'])
        self.user_id=1
        self.assertEqual(self.client.delete('/model-services/personal/llm').status_code,200)
        with self.sessions() as db:
            versions=db.scalars(select(PersonalModelVersion)).all()
            self.assertTrue(all(v.revoked_at is not None for v in versions))
            self.assertTrue(all(v.credential_ciphertext is None for v in versions))
            with self.assertRaises(ModelConfigError): resolve_version(db,1,'llm',versions[0].id)

    def test_invalid_key_or_missing_master_key_never_echoes_secret(self):
        bad={**self.payload,'key_action':'keep','api_key':'do-not-echo'}
        response=self.client.put('/model-services/personal/llm',json=bad)
        self.assertEqual(response.status_code,422)
        self.assertNotIn('do-not-echo',response.text)
        leaked={**self.payload,'endpoint':'https://example.test/v1/secret-for-user-one'}
        response=self.client.put('/model-services/personal/llm',json=leaked)
        self.assertEqual(response.status_code,422)
        self.assertNotIn(self.payload['api_key'],response.text)
        with patch.object(settings,'model_service_master_key',''):
            response=self.client.put('/model-services/personal/llm',json=self.payload)
        self.assertEqual(response.status_code,503)
        self.assertNotIn(self.payload['api_key'],response.text)
        self.assertEqual(self.client.put('/model-services/personal/embedding',json=self.payload).status_code,404)

    def test_run_binding_preserves_version_and_honors_revocation(self):
        self.assertEqual(self.client.put('/model-services/personal/llm',json=self.payload).status_code,200)
        with self.sessions.begin() as db:
            db.add(AgentRun(id='run-1', user_id=1, request_id='req-1', status='running', created_at=datetime(2026,1,1)))
            db.flush()
            binding = bind_run(db, 1, 'run-1')
            first_id = binding.llm_version_id
            with self.assertRaises(ModelConfigError):
                resolve_run_model(db, 2, 'run-1', 'llm')
            with self.assertRaises(ModelConfigError):
                resolve_run_model(db, 1, 'run-1', 'reranker')
        update={**self.payload,'model_name':'model-b','key_action':'keep','api_key':''}
        self.assertEqual(self.client.put('/model-services/personal/llm',json=update).status_code,200)
        with self.sessions() as db:
            old = resolve_run_model(db, 1, 'run-1', 'llm')
            self.assertEqual((old.id, old.model_name), (first_id, 'model-a'))
        self.assertEqual(self.client.delete('/model-services/personal/llm').status_code,200)
        with self.sessions() as db, self.assertRaises(ModelConfigError):
            resolve_run_model(db, 1, 'run-1', 'llm')

    def test_connection_test_is_rate_limited_per_saved_configuration(self):
        self.assertEqual(self.client.put('/model-services/personal/llm', json=self.payload).status_code, 200)
        with patch('app.services.model_connection_test.test_connection', return_value={'status':'ok'}) as check:
            self.assertEqual(self.client.post('/model-services/personal/llm/test').status_code, 200)
            self.assertEqual(self.client.post('/model-services/personal/llm/test').status_code, 429)
            self.assertEqual(check.call_count, 1)
