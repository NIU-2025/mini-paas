import json
import unittest
from unittest.mock import patch
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from app.agent.tools.dispatcher import bounded_token_result
from app.core.config import settings
from app.core.token_budget import BudgetError, prepare_messages, count_object


class Reliability(unittest.TestCase):
    def test_unsafe_single(self):
        with self.assertRaises(BudgetError):
            bounded_token_result({"data": {"uid": "a" * 5000}}, 60)

    def test_paired_context(self):
        msgs = [HumanMessage(content="query")]
        for i in ("old", "new"):
            msgs.extend(
                [
                    AIMessage(
                        content="",
                        tool_calls=[dict(name="get_instance_logs", id=i, args={})],
                    ),
                    ToolMessage(
                        name="get_instance_logs",
                        tool_call_id=i,
                        content=json.dumps(
                            dict(
                                ok=True,
                                tool_name="get_instance_logs",
                                data={
                                    "logs": (
                                        "long log " * 500 if i == "old" else "recent"
                                    )
                                },
                            )
                        ),
                    ),
                ]
            )
        original = msgs[2].content
        with patch.object(settings, "internal_budget_tool_results_tokens", 400):
            prepared, stats = prepare_messages(msgs)
        self.assertEqual(msgs[2].content, original)
        self.assertEqual(prepared[-1], msgs[-1])
        self.assertEqual(prepared[2].tool_call_id, "old")
        self.assertTrue(json.loads(prepared[2].content)["data"]["truncated"])
        self.assertLessEqual(stats["tool_compression"]["after_tokens"], 400)

    def test_batch(self):
        from app.agent.tool_results import allocate

        results = [
            dict(
                ok=True,
                tool_name="get_instance_detail",
                data={"id": i, "data": {"uid": "长" * 6000 if i == 2 else "ok"}},
            )
            for i in range(3)
        ]
        calls = [dict(id=str(i), name=r["tool_name"]) for i, r in enumerate(results)]

        def run(rows, reads):
            return allocate(rows, reads, 400, lambda i, b: None)

        view = run(results, calls)
        self.assertEqual(view, run(results[::-1], calls[::-1])[::-1])
        self.assertEqual(view[:2], results[:2])
        self.assertEqual(view[2]["data_status"], "unavailable")
        self.assertLessEqual(sum(map(count_object, view)), 400)

    def test_pages_and_nested_log(self):
        from app.agent.tool_results import allocate, describe

        for data in (
            {"items": [{"name": f"资源{i}"} for i in range(300)], "total": 300},
            {"data": {"logs": "测试🍎" * 2000 + "结尾", "container": "app"}},
        ):
            item = dict(ok=True, tool_name="get_instance_logs", data=data)
            reports = []
            result = allocate(
                [item], [dict(id="a")], 220, lambda i, b: reports.append(b)
            )[0]
            self.assertLessEqual(count_object(result), 220)
            self.assertEqual(reports[0]["after_tokens"], count_object(result))
            self.assertEqual(describe(result)["data_status"], "partial")
            if "items" in data:
                self.assertEqual(
                    len(result["data"]["items"]), result["data"]["returned"]
                )
                self.assertEqual(result["data"]["total"], 300)
            else:
                self.assertTrue(result["data"]["data"]["logs"].endswith("结尾"))
                self.assertGreater(result["data"]["data"]["omitted_prefix_chars"], 0)

    def test_write_protection_and_minimum(self):
        from app.agent.tool_results import allocate

        item = dict(ok=True, tool_name="list_my_instances", data=list(range(300)))
        for protect, budget in ((True, 100), (False, 0), (False, 2)):
            with self.assertRaises(BudgetError):
                allocate(
                    [item], [dict(id="a")], budget, lambda i, b: None, protect=protect
                )

    def test_outcomes(self):
        from types import SimpleNamespace
        from app.agent.tool_results import Outcome, describe

        plan = SimpleNamespace(
            controlled=False, mixed=False, business_status="完成", rows=[], details={}
        )
        outcome = Outcome()
        empty = dict(ok=True, tool_name="list_my_instances", data=[])
        self.assertEqual(describe(empty)["data_status"], "no_data")
        outcome.observe(empty)
        self.assertEqual(outcome.status(plan, {}), "succeeded")
        outcome.observe(
            dict(
                ok=False, tool_name="get_instance_logs", error={"code": "TOOL_TIMEOUT"}
            )
        )
        self.assertEqual(outcome.status(plan, {}), "partial")
        outcome.observe(
            dict(ok=False, tool_name="get_instance_detail", error={"code": "FORBIDDEN"})
        )
        self.assertEqual(outcome.status(plan, {}), "failed")
