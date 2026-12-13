import unittest
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch
from pydantic import ValidationError
from app.agent.tools.platform import build_registry


class MonitoringToolTests(unittest.TestCase):
    def test_roles_and_scope(self):
        registry = build_registry()
        visible = {t.name for t in registry.visible({'user'})}
        self.assertIn('get_my_instance_metrics', visible)
        self.assertNotIn('get_node_events', visible)
        schema = registry.get('get_my_instance_metrics').input_schema
        for field in ('namespace', 'node', 'promql', 'url'):
            with self.assertRaises(ValidationError):
                schema.model_validate({'instance_id': 1, field: 'foreign'})

    @patch('app.services.monitoring_service.prom.history')
    def test_own_history_uses_database_namespace_and_deployment(self, history):
        tool = build_registry().get('get_my_instance_metrics')
        db = MagicMock()
        db.scalars.return_value.all.return_value = [Obj(user_id=1, id=7, deployment_name='mp-7')]
        history.return_value = {'status': 'partial', 'data': {'timestamps': [1, 2, 3], 'series': {
            'cpu': {'unit': 'm', 'values': [0, 5, None], 'status': 'partial'}}}}
        result = tool.handler(db, Obj(id=1, namespace_name='niu1'), tool.input_schema(instance_id=7))
        expr = history.call_args.args[0]['cpu'][1]
        self.assertIn('namespace="niu1"', expr)
        self.assertIn('pod=~"(mp-7)-', expr)
        self.assertEqual(result['data']['cpu']['average'], 2.5)
        self.assertIsNone(result['data']['cpu']['latest'])

    @patch('app.services.monitoring_service.prom.history')
    def test_no_cross_owner_query(self, history):
        tool = build_registry().get('get_my_instance_metrics')
        db = MagicMock()
        db.scalars.return_value.all.return_value = []
        with self.assertRaises(PermissionError):
            tool.handler(db, Obj(id=1), tool.input_schema(instance_id=2))
        history.assert_not_called()
