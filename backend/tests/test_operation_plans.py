import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.agent.operation_plans import sync_external
from app.agent.tools.platform import OperationPlanInput, build_registry


def action(name, target, *deps):
    args = ({'name': target, 'image_id': 1, 'cpu_millicores': 250, 'memory_mib': 256, 'storage_gib': 1}
            if name == 'create' else {'instance_id': target})
    return {'action': name, 'arguments': args, 'depends_on': list(deps)}


class PlanTests(unittest.TestCase):
    def test_internal_tools_are_not_advertised(self):
        registry = build_registry(enable_writes=True)
        self.assertEqual([t.name for t in registry.visible({'user'}) if t.risk_level == 'write'],
                         ['plan_instance_operations'])
        self.assertTrue(registry.get('delete_instance').requires_approval)

    def test_resource_and_explicit_dependencies(self):
        plan = OperationPlanInput(operations=[action('delete', 1), action('stop', 2), action('delete', 2),
                                              action('create', 'a'), action('create', 'b', 1)])
        self.assertEqual(plan.dependencies(), {0: [], 1: [], 2: [1], 3: [0, 2], 4: [0, 1, 2, 3]})

    def test_invalid_plans(self):
        stop = action('stop', 1)
        for ops in ([], [stop, stop], [action('stop', i) for i in range(1, 7)],
                    [action('other', 1)], [action('start', True)], [action('stop', 1, 0)],
                    [action('stop', 1, 1)], [action('stop', 1, 1), action('delete', 1)],
                    [action('stop', 1, 1), action('start', 2, 0)],
                    [dict(stop, arguments={'instance_id': 1, 'user_id': 2})],
                    [dict(stop, action='create')]):
            with self.subTest(ops=ops), self.assertRaises(ValueError):
                OperationPlanInput(operations=ops)

    def test_accepted_waits_unknown_blocks_only_descendants(self):
        items = [SimpleNamespace(id=i, depends_on=deps, status='planned', operation_id=None)
                 for i, deps in enumerate([[], [0], [1], []])]
        op = SimpleNamespace(approval_status='approved', execution_status='accepted', after_state=None,
                             intent_committed_at=object(), result_summary=None, error_code=None)
        sync_external(MagicMock(), items, {0: op})
        self.assertEqual([i.status for i in items], ['waiting_external', 'planned', 'planned', 'planned'])
        op.execution_status = 'unknown'
        sync_external(MagicMock(), items, {0: op})
        op.execution_status = 'succeeded'
        sync_external(MagicMock(), items, {0: op})
        self.assertEqual([i.status for i in items], ['unknown', 'blocked', 'blocked', 'planned'])
