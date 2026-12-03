import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from fastapi import HTTPException
from app.api.users import user_info, set_user_status, set_user_roles, list_users, change_password
from app.schemas.admin import PasswordUpdate, RoleUpdate, StatusUpdate
from app.core.security import hash_password, verify_password


class UserApiTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=2, username='alice', email='a@example.com',
            roles=[SimpleNamespace(role_code='user')], status='active', namespace_name='alice',
            namespace_status='ready', token_version=4, created_at=None)
        self.db = Mock()
        self.db.get.return_value = self.user

    def test_user_info_contains_no_password(self):
        info = user_info(self.user)
        self.assertEqual(info['roles'], ['user'])
        self.assertNotIn('password_hash', info)

    def test_status_update_invalidates_old_token(self):
        set_user_status(2, StatusUpdate(status='disabled'), self.user, self.db)
        self.assertEqual(self.user.status, 'disabled')
        self.assertEqual(self.user.token_version, 5)

    def test_missing_target_returns_404(self):
        self.db.get.return_value = None
        with self.assertRaises(HTTPException) as error:
            set_user_status(99, StatusUpdate(status='disabled'), self.user, self.db)
        self.assertEqual(error.exception.status_code, 404)

    def test_admin_can_assign_known_roles(self):
        self.db.scalars.return_value.all.return_value = [SimpleNamespace(role_code='admin')]
        result = set_user_roles(2, RoleUpdate(roles=['admin']), self.user, self.db)
        self.assertEqual(result['roles'], ['admin'])
        self.db.commit.assert_called_once()

    def test_unknown_role_is_rejected(self):
        self.db.scalars.return_value.all.return_value = []
        with self.assertRaises(HTTPException) as error:
            set_user_roles(2, RoleUpdate(roles=['unknown']), self.user, self.db)
        self.assertEqual(error.exception.status_code, 422)

    def test_admin_list_returns_paginated_result(self):
        self.db.scalar.return_value = 1
        self.db.scalars.return_value.all.return_value = [self.user]
        result = list_users(1, 20, self.user, self.db)
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['items'][0]['username'], 'alice')

    def test_change_password_requires_current_password_and_revokes_tokens(self):
        self.user.password_hash = hash_password('old-password')
        body = PasswordUpdate(current_password='old-password', new_password='new-password')
        change_password(body, self.user, self.db)
        self.assertTrue(verify_password('new-password', self.user.password_hash))
        self.assertEqual(self.user.token_version, 5)

    def test_change_password_rejects_wrong_current_password(self):
        self.user.password_hash = hash_password('old-password')
        with self.assertRaises(HTTPException):
            change_password(PasswordUpdate(current_password='wrong-pass', new_password='new-password'), self.user, self.db)
        self.db.commit.assert_not_called()
