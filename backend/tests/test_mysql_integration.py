"""Optional local MySQL tests; every test runs inside an outer rollback transaction."""
import os
import secrets
import unittest
from datetime import timedelta
from unittest.mock import patch
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from fastapi import HTTPException
from app.api.auth import login, register, reset_password
from app.core.security import decode_access_token, hash_code
from app.db.session import engine
from app.models import EmailVerificationCode, User
from app.schemas.auth import LoginRequest, RegisterRequest, ResetRequest
from app.services.verification_service import send_code, utcnow


@unittest.skipUnless(os.environ.get('MINI_PAAS_MYSQL_TESTS') == '1', 'requires migrated local MySQL')
class MySQLIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.connection = engine.connect()
        self.transaction = self.connection.begin()
        self.db = Session(bind=self.connection, join_transaction_mode='create_savepoint')
        self.email = f'test-{secrets.token_hex(8)}@example.com'
        self.username = 'test-' + secrets.token_hex(8)
        self.pepper = patch('app.core.security.settings.email_code_pepper', 'pepper-' * 8)
        self.jwt = patch('app.core.security.settings.jwt_secret_key', 'test-key-' * 8)
        self.pepper.start()
        self.jwt.start()

    def tearDown(self):
        self.db.close()
        self.transaction.rollback()
        self.connection.close()
        self.pepper.stop()
        self.jwt.stop()

    def add_code(self, purpose):
        now = utcnow()
        self.db.add(EmailVerificationCode(email=self.email, purpose=purpose,
            code_hash=hash_code(self.email, purpose, '123456'), expires_at=now + timedelta(minutes=5),
            attempts=0, created_at=now))
        self.db.flush()

    def test_registration_namespace_failure_and_password_reset(self):
        self.add_code('register')
        def fail_namespace(db, user):
            user.namespace_status = 'failed'
            db.commit()
            return False
        with patch('app.api.auth.provision_user_namespace', side_effect=fail_namespace):
            result = register(RegisterRequest(username=self.username, email=self.email,
                                              code='123456', password='old-password'), self.db)
        self.assertEqual(result['namespace_status'], 'failed')
        self.assertEqual(result['roles'], ['user'])
        old_token = login(LoginRequest(account=self.email, password='old-password'), self.db)['access_token']
        self.add_code('reset_password')
        reset_password(ResetRequest(email=self.email, code='123456', new_password='new-password'), self.db)
        user = self.db.get(User, result['id'])
        self.assertNotEqual(decode_access_token(old_token)['ver'], user.token_version)
        self.assertTrue(login(LoginRequest(account=self.username, password='new-password'), self.db)['access_token'])

    def test_code_send_is_persisted_and_cooldown_applies(self):
        # The sender uses its own committed connection, so clean only this random test address.
        try:
            with patch('app.services.verification_service.send_verification_email') as sender:
                send_code(self.db, self.email, 'register', None)
                send_code(self.db, self.email, 'register', None)
            self.assertEqual(sender.call_count, 1)
            with engine.connect() as conn:
                count = conn.scalar(select(func.count()).select_from(EmailVerificationCode)
                                    .where(EmailVerificationCode.email == self.email))
            self.assertEqual(count, 1)
        finally:
            with engine.begin() as conn:
                conn.execute(delete(EmailVerificationCode).where(EmailVerificationCode.email == self.email))

    def test_duplicate_email_is_rejected_by_database_constraint(self):
        self.db.add(User(username=self.username, email=self.email, password_hash='hash', status='active',
                         namespace_name=self.username, namespace_status='pending', token_version=0))
        self.db.commit()
        self.add_code('register')
        with self.assertRaises(HTTPException) as error:
            register(RegisterRequest(username=self.username + '-2', email=self.email,
                                     code='123456', password='valid-password'), self.db)
        self.assertEqual(error.exception.status_code, 409)
