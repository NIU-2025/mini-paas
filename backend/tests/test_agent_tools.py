import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import BaseModel, ConfigDict
from app.agent.tools.registry import Tool, ToolRegistry
from app.agent.tools.dispatcher import bounded_token_result, dispatch
from app.core.token_budget import BudgetError
from app.agent.tools.platform import InstanceInput, NamespaceInput, _redact, build_registry, get_instance_detail, get_namespace_detail, list_available_images, get_instance_options


class EmptyInput(BaseModel):
    model_config = ConfigDict(extra='forbid')


class AgentToolTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.handler = MagicMock(return_value={'value': 1})
        self.registry.register(Tool('admin_only', 'admin query', EmptyInput, self.handler, frozenset({'admin'})))
        self.user = SimpleNamespace(id=1, status='active', roles=[SimpleNamespace(role_code='user')])
        self.db = MagicMock()

    def test_denied_admin_tool_is_audited_and_not_called(self):
        result = dispatch(self.registry, self.db, self.user, 'run-1', 'conversation-1', 'call-1', 'admin_only', {})
        self.assertFalse(result['ok'])
        self.assertEqual(result['error']['code'], 'FORBIDDEN')
        self.handler.assert_not_called()
        self.assertEqual(self.db.add.call_args.args[0].authorization_status, 'denied')

    def test_unknown_tool_is_never_executed(self):
        result = dispatch(self.registry, self.db, self.user, 'run-1', 'conversation-1', 'call-1', 'shell', {})
        self.assertFalse(result['ok'])
        self.handler.assert_not_called()

    def test_unexpected_arguments_are_rejected(self):
        self.user.roles[0].role_code = 'admin'
        result = dispatch(self.registry, self.db, self.user, 'run-1', 'conversation-1', 'call-1', 'admin_only', {'namespace': 'other'})
        self.assertEqual(result['error']['code'], 'INVALID_ARGUMENTS')
        self.handler.assert_not_called()

    def test_writable_tool_cannot_be_registered(self):
        with self.assertRaises(ValueError):
            self.registry.register(Tool('mutate', 'bad', EmptyInput, self.handler, frozenset({'admin'}), risk_level='write'))

    def test_write_tool_requires_approval_and_own_scope(self):
        self.registry.register(Tool('write', 'write', EmptyInput, self.handler, frozenset({'user'}),
                                    risk_level='write', requires_approval=True))
        with self.assertRaises(ValueError):
            self.registry.register(Tool('cluster_write', 'write', EmptyInput, self.handler, frozenset({'admin'}),
                risk_level='write', requires_approval=True, resource_scope='cluster'))
        result = dispatch(self.registry, self.db, self.user, 'run', 'conversation', 'call', 'write', {})
        self.assertFalse(result['ok'])
        self.handler.assert_not_called()

    def test_visible_tools_follow_roles(self):
        self.assertEqual(self.registry.visible({'user'}), [])
        self.assertEqual([tool.name for tool in self.registry.visible({'admin'})], ['admin_only'])

    def test_instance_options_distinguish_presets_from_dynamic_ranges(self):
        with patch('app.agent.tools.platform.settings.instance_max_cpu_millicores', 1800), \
             patch('app.agent.tools.platform.settings.instance_max_memory_mib', 1700), \
             patch('app.agent.tools.platform.settings.instance_max_storage_gib', 15):
            result = get_instance_options(self.db, self.user, EmptyInput())
        self.assertEqual(result['presets']['cpu_millicores'], [250, 500, 1000])
        self.assertEqual(result['resource_ranges']['cpu_millicores'], {'min': 250, 'max': 1800, 'unit': 'm'})
        self.assertEqual(result['resource_ranges']['memory_mib'], {'min': 256, 'max': 1700, 'unit': 'MiB'})
        self.assertEqual(result['resource_ranges']['storage_gib'], {'min': 1, 'max': 15, 'unit': 'GiB'})
        self.assertIn('namespace_quota', result)

    def test_images_query_filters_workload_prefix_and_exposes_ssh(self):
        self.db.scalars.return_value.all.return_value = [SimpleNamespace(id=1, display_name='image',
            description='', image_ref='registry/mini-paas/workloads/image:1', ssh_supported=True)]
        result = list_available_images(self.db, self.user, EmptyInput())
        statement = self.db.scalars.call_args.args[0]
        self.assertIn('container_images.image_ref', str(statement))
        self.assertTrue(result[0]['ssh_supported'])

    def test_other_users_instance_is_rejected_before_kubernetes_access(self):
        self.db.get.return_value = SimpleNamespace(id=8, user_id=2)
        with self.assertRaises(PermissionError):
            get_instance_detail(self.db, self.user, InstanceInput(instance_id=8))

    def test_only_readonly_tools_are_registered(self):
        registry = build_registry()
        tools = registry.visible({'admin'})
        self.assertIn('list_my_instances', {tool.name for tool in tools})
        self.assertIn('list_abnormal_workloads', {tool.name for tool in tools})
        self.assertTrue(all(tool.risk_level == 'readonly' and not tool.requires_approval for tool in tools))
        self.assertNotIn('get_cluster_overview', {tool.name for tool in registry.visible({'user'})})

    def test_normal_user_cannot_supply_admin_event_namespace(self):
        result = dispatch(build_registry(), self.db, self.user, 'run-1', 'conversation-1', 'call-1',
                          'get_pod_events', {'namespace': 'other', 'pod_name': 'pod'})
        self.assertEqual(result['error']['code'], 'INVALID_ARGUMENTS')

    def test_event_tool_has_distinct_admin_schema(self):
        tool = build_registry().get('get_pod_events')
        parsed = tool.admin_input_schema.model_validate({'namespace': 'system', 'pod_name': 'pod'})
        self.assertEqual(parsed.namespace, 'system')

    def test_timed_out_execution_cannot_later_report_success(self):
        self.user.roles[0].role_code = 'admin'
        self.db.execute.return_value.rowcount = 0
        result = dispatch(self.registry, self.db, self.user, 'run-1', 'conversation-1', 'call-1', 'admin_only', {})
        self.assertEqual(result['error']['code'], 'TOOL_TIMEOUT')

    def test_large_scalar_result_is_not_silently_corrupted(self):
        with self.assertRaises(BudgetError):
            bounded_token_result({'ok': True, 'data': 'A' * 10000}, 100)

    def test_json_and_bearer_secrets_are_redacted_from_logs(self):
        result = _redact('{"password":"secret-value", "api_key": "abc123"} Authorization: Bearer example.token')
        for secret in ('secret-value', 'abc123', 'example.token'):
            self.assertNotIn(secret, result)

    @patch('app.agent.tools.platform.monitoring_service.workspace')
    def test_admin_namespace_lookup_does_not_claim_admin_owns_namespace(self, workspace):
        get_namespace_detail(self.db, self.user, NamespaceInput(namespace='another-user'))
        self.assertIsNone(workspace.call_args.args[0].username)
        self.assertEqual(workspace.call_args.kwargs['namespace'], 'another-user')

    def test_timed_out_queued_tool_never_invokes_handler(self):
        self.user.roles[0].role_code = 'admin'
        result = dispatch(self.registry, self.db, self.user, 'run', 'conversation', 'call', 'admin_only', {},
                          cancelled=lambda: True)
        self.assertEqual(result['error']['code'], 'TOOL_TIMEOUT')
        self.handler.assert_not_called()

    def test_audit_discards_string_arguments(self):
        class InputWithValues(BaseModel):
            model_config = ConfigDict(extra='forbid')
            resource: str
            limit: int
        registry = ToolRegistry()
        registry.register(Tool('query', 'query', InputWithValues, self.handler, frozenset({'user'})))
        dispatch(registry, self.db, self.user, 'run', 'conversation', 'call', 'query',
                 {'resource': 'sensitive-value', 'limit': 2})
        audit = self.db.add.call_args.args[0]
        self.assertEqual(audit.arguments, {'limit': 2})
