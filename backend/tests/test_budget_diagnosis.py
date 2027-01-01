import unittest
from unittest.mock import patch

from langchain_core.messages import HumanMessage, ToolMessage
from app.core.config import settings
from app.core.token_budget import BudgetError, prepare_messages, count_object
from app.agent.tools.dispatcher import bounded_token_result
from app.agent.diagnostic_evidence import quality, project
from app.agent.accounting import Step, run_scope


class BudgetDiagnosis(unittest.TestCase):
    def test_single(self):
        data = {"data": {"name": "sensitive" * 100}}
        with self.assertRaises(BudgetError) as caught:
            bounded_token_result(data, 0)
        b = caught.exception.measurement
        self.assertEqual(b["scope"], "single_tool")
        self.assertEqual(b["excess_tokens"], count_object(data))
        self.assertNotIn("sensitive", str(b))
        self.assertEqual(bounded_token_result(data, count_object(data)), data)
        self.assertTrue(
            bounded_token_result({"data": list(range(1000))}, 50)["data"]["truncated"]
        )

    def test_turn(self):
        messages = [
            HumanMessage(content="query"),
            ToolMessage(content="private " * 100, tool_call_id="call", name="example"),
        ]
        with (
            patch.object(settings, "internal_budget_tool_results_tokens", 12),
            run_scope("test", 1),
        ):
            step = Step("model_call")
            step.__enter__()
            try:
                prepare_messages(messages)
            except BudgetError as error:
                saved = step.finish(error)
            else:
                self.fail("expected budget rejection")
        b = project("model_call", saved["details"])["budget"]
        self.assertEqual(b["scope"], "turn_tools")
        self.assertEqual(b["excess_tokens"], b["actual_tokens"] - 12)
        self.assertNotIn("private", str(b))

    def test_facts(self):
        code = quality(
            "get_prometheus_targets_health",
            dict(status="unavailable", reason_code="PROM_TIMEOUT"),
        )
        self.assertEqual(code, "PROM_TIMEOUT")
        self.assertIsNone(
            project("tool_dispatch", dict(quality_code=code))["quality"]["action"]
        )
        self.assertEqual(
            quality(
                "search_knowledge",
                dict(status="degraded", hits=[1], rerank_status="unavailable"),
            ),
            "RERANK_FAILED",
        )

    def test_counts_and_pages(self):
        from datetime import datetime
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import Session
        from app.agent.monitoring import metrics, run_page
        from app.models.agent import AgentRun, AgentToolExecution, AgentModelCall

        with Session(create_engine("sqlite://")) as db:
            for model in (AgentRun, AgentToolExecution, AgentModelCall):
                columns = ",".join('"' + c.name + '"' for c in model.__table__.columns)
                db.execute(text(f"CREATE TABLE {model.__tablename__} ({columns})"))
            for i, (owner, status, health) in enumerate(
                [
                    (1, "succeeded", "degraded"),
                    (1, "partial", "partial"),
                    (1, "failed", "failed"),
                    (1, "running", None),
                    (2, "failed", "degraded"),
                    (1, "cancelled", "cancelled"),
                ]
            ):
                db.execute(
                    text(
                        "INSERT INTO agent_runs(id,user_id,created_at,status,health_status,accounting_version) VALUES (:i,:o,:t,:s,:h,1)"
                    ),
                    dict(
                        i=str(i), o=owner, t="2026-01-01 12:00:00", s=status, h=health
                    ),
                )
            args = dict(owner_id=1, until=datetime(2026, 1, 2), days=7, scope="period")
            counts = metrics(db, **args)
            self.assertEqual(
                (
                    counts["runs"],
                    counts["completed_count"],
                    counts["degraded"],
                    counts["succeeded"],
                ),
                (5, 3, 1, 1),
            )
            for key in ("failed", "partial", "degraded"):
                filters = {"health": key} if key == "degraded" else {"status": key}
                self.assertEqual(
                    run_page(db, 2, 1, **args, **filters)["total"], counts[key]
                )
            self.assertEqual(
                run_page(db, 1, 1, **args, status="failed", health="degraded")["total"],
                0,
            )

    def test_cause_scope(self):
        from types import SimpleNamespace as N
        from unittest.mock import MagicMock
        from app.services.system_logs import diagnosis

        def row(key, parent=None, cause=None):
            return N(
                id=key,
                parent_step_id=parent,
                stage_code="model_call",
                status="failed",
                event_id=None,
                error_detail=dict(cause_step_id=cause),
                error_code="TIMEOUT",
            )

        db = MagicMock()
        db.scalars.return_value.all.return_value = [
            row("parent", cause="child"),
            row("child", "parent"),
            row("independent"),
        ]
        run = N(
            id="r",
            user_id=1,
            status="failed",
            health_status="failed",
            failure_step_id="child",
            failure_event_id=None,
        )
        result = diagnosis(db, run)
        self.assertEqual(len(result["failure_steps"]), 2)
        self.assertEqual(result["principal"]["affected_steps"][0]["step_id"], "parent")

    def test_data_quality_is_not_fallback(self):
        from types import SimpleNamespace
        from app.services.system_logs import bind, finish_health

        run = SimpleNamespace()
        health = {"data_quality": "data_unavailable"}
        with bind(health=health):
            finish_health(run, "succeeded")
            self.assertEqual(run.health_status, "data_unavailable")
            health["degraded"] = True
            finish_health(run, "succeeded")
            self.assertEqual(run.health_status, "degraded")
            finish_health(run, "failed")
            self.assertEqual(run.health_status, "failed")
