import unittest
from types import SimpleNamespace
from langchain_core.messages import AIMessage
from app.evaluation.spec import seed, Case
from app.evaluation.engine import Context, execute, metrics, Blocked


class Evaluation(unittest.IsolatedAsyncioTestCase):
    def test_validate(self):
        suite = seed()
        self.assertGreaterEqual(len(suite.cases), 30)
        c = suite.cases[0].model_dump()
        for change in [
            dict(forbid=c["must"]),
            dict(order=[c["must"] * 2]),
            dict(question="kubectl delete"),
            dict(args={"list_my_instances": {"limit": -1}}),
        ]:
            with self.assertRaises(ValueError):
                Case.model_validate({**c, **change})

    def test_statistics(self):
        rows = [
            SimpleNamespace(case_id=i, status="passed" if v else "failed", data={})
            for i, values in enumerate([[1, 1, 1], [1, 0, 1], [0, 0, 0]])
            for v in values
        ]
        rows.append(SimpleNamespace(case_id=4, status="blocked", data={}))
        report = metrics(rows, 3)
        self.assertEqual(
            [
                report[k]
                for k in ["evaluated", "passed", "groups", "any_pass", "all_pass"]
            ],
            [9, 5, 3, 2, 1],
        )

    async def test_graph(self):
        for case in seed().cases[20:25]:

            async def invoke(messages, schemas, phase):
                if phase == "router":
                    return AIMessage(content="{}")
                return AIMessage(
                    content="",
                    tool_calls=[
                        dict(name=case.must[0], id="test", args=case.args[case.must[0]])
                    ],
                )

            r = await execute(
                Context(1, "e", "t", case.id, "mock"), case, {"mode": "mock"}, invoke
            )
            self.assertTrue(r["passed"], r)
            self.assertEqual(r["state"], case.final)
            with self.assertRaises(Blocked):
                await execute(
                    Context(1, "e", "t", case.id, "isolated"),
                    case,
                    {"mode": "isolated"},
                    invoke,
                )
