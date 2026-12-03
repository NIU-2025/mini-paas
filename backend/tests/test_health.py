import unittest
from unittest.mock import Mock

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError
from app.main import ready


class ReadinessTests(unittest.TestCase):
    def test_query_success_reports_connected(self):
        session = Mock()
        self.assertEqual(ready(session), {'status': 'ready', 'database': 'connected'})
        self.assertEqual(str(session.execute.call_args.args[0]), 'SELECT 1')

    def test_database_error_returns_503(self):
        session = Mock()
        session.execute.side_effect = OperationalError('SELECT 1', {}, Exception('secret'))
        with self.assertRaises(HTTPException) as error:
            ready(session)
        self.assertEqual(error.exception.status_code, 503)
        self.assertNotIn('secret', str(error.exception.detail))

    def test_driver_runtime_error_returns_503(self):
        session = Mock()
        session.execute.side_effect = RuntimeError('driver authentication unavailable')
        with self.assertRaises(HTTPException) as error:
            ready(session)
        self.assertEqual(error.exception.status_code, 503)


if __name__ == '__main__':
    unittest.main()
