import unittest

from app.db.base import Base
from app.models import EmailVerificationCode, Role, User


class Phase2ModelTests(unittest.TestCase):
    def test_required_tables_and_constraints_are_registered(self):
        tables = Base.metadata.tables
        self.assertTrue({'users', 'roles', 'user_roles', 'email_verification_codes'} <= set(tables))
        for column in ('username', 'email', 'namespace_name'):
            self.assertTrue(tables['users'].c[column].unique)
        self.assertEqual(set(tables['user_roles'].primary_key.columns.keys()), {'user_id', 'role_id'})
        self.assertEqual({index.name for index in tables['email_verification_codes'].indexes},
                         {'ix_email_codes_email_purpose_created', 'ix_email_codes_expires_at'})


if __name__ == '__main__':
    unittest.main()
