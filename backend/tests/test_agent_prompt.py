import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from app.agent.chat import build_permission_context
from app.agent.prompts.manager import load_prompt
from app.agent.tools.platform import build_registry
from app.agent.tools.registry import ToolRegistry


class PromptTests(unittest.TestCase):
    def test_write_template_is_loaded_only_when_requested_and_changes_version(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for name in ('system.md', 'kubernetes_readonly.md', 'kubernetes_write.md', 'response_format.md'):
                (directory / name).write_text(name, encoding='utf-8')
            readonly, readonly_version = load_prompt(directory=directory)
            write, write_version = load_prompt(directory=directory, include_write=True)
            self.assertNotIn('kubernetes_write.md', readonly)
            self.assertIn('kubernetes_write.md', write)
            self.assertNotEqual(readonly_version, write_version)
            (directory / 'kubernetes_write.md').write_text('', encoding='utf-8')
            with self.assertRaises(ValueError):
                load_prompt(directory=directory, include_write=True)
    def test_prompt_is_versioned_and_marks_external_content_untrusted(self):
        prompt, version = load_prompt()
        self.assertTrue(version)
        self.assertIn('不可信', prompt)
        self.assertIn('只读', prompt)

    def test_prompt_covers_scope_permissions_and_kubernetes_evidence(self):
        prompt, _ = load_prompt()
        for phrase in ('集群级', '节点级', 'Namespace 级', '用户级', '实例级',
                       '不得通过查询更小范围', 'FORBIDDEN', 'UNKNOWN_TOOL',
                       'INVALID_ARGUMENTS', 'TOOL_ERROR', 'TOOL_TIMEOUT',
                       '不能证明其所在 Node', '不得把缺失值当成 0'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prompt)

    def test_permission_context_uses_actual_user_and_admin_tools(self):
        registry = build_registry()
        user_context = build_permission_context(registry, {'user'})
        admin_context = build_permission_context(registry, {'admin'})
        self.assertIn('当前账号角色：普通用户', user_context)
        self.assertIn('当前账号角色：管理员', admin_context)
        user_available = user_context.split('以下已启用的受限范围查询工具未授权给当前角色：')[0]
        self.assertIn('list_my_instances：查询我的实例', user_available)
        self.assertIn('list_available_images：查询可用镜像', user_available)
        self.assertNotIn('get_cluster_overview：', user_available)
        self.assertIn('查询集群概览', user_context)
        self.assertIn('get_cluster_overview：查询集群概览', admin_context)
        self.assertNotIn('以下已启用的受限范围查询工具未授权给当前角色：', admin_context)

    def test_unknown_role_and_disabled_tools_do_not_grant_permissions(self):
        source = build_registry()
        registry = ToolRegistry()
        registry.register(replace(source.get('get_cluster_overview'), enabled=False))
        registry.register(source.get('list_available_images'))
        context = build_permission_context(registry, {'unknown'})
        self.assertIn('当前账号角色：其他或未知角色', context)
        self.assertIn('当前角色没有对应的可用查询工具', context)
        self.assertNotIn('查询集群概览', context)
        self.assertNotIn('list_available_images：', context)

    def test_role_restricted_cluster_capability_comes_from_registry_metadata(self):
        source = build_registry()
        registry = ToolRegistry()
        registry.register(replace(source.get('get_cluster_overview'),
                                  name='custom_cluster_tool', description='查询自定义集群指标',
                                  allowed_roles=frozenset({'operator'})))
        context = build_permission_context(registry, {'user'})
        self.assertIn('查询自定义集群指标', context)
        self.assertNotIn('custom_cluster_tool：', context)
