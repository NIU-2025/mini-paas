import json
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch

from app.agent.controller_metrics import aggregate, quantity, read_usage
from app.agent.prompts.intent_router import route_messages
from app.agent.resource_answer import normalize
from app.core.config import settings
from app.core.token_budget import count_object
from app.services.platform_controllers import related_pods


def entity(name, owner=None):
    return NS(
        metadata=NS(
            name=name,
            uid=name,
            namespace="ns",
            labels={},
            owner_references=[owner] if owner else [],
        )
    )


def container(name, limit="100m"):
    return NS(name=name, resources=NS(limits={"cpu": limit, "memory": "128Mi"}))


def pod(name):
    obj = entity(name)
    obj.status = NS(phase="Running")
    obj.spec = NS(containers=[container("one"), container("two")])
    return obj


def item():
    return dict(
        timestamp=datetime.now(timezone.utc).isoformat(),
        window="15s",
        usage={"cpu": "9"},
        containers=[
            dict(name=n, usage={"cpu": "10000000n", "memory": "1Mi"})
            for n in ("one", "two")
        ],
    )


class ControllerMetrics(unittest.TestCase):
    def test_multiple_pods_and_containers(self):
        pods = [pod(str(i)) for i in range(7)]
        samples = {("ns", p.metadata.name): item() for p in pods}
        data = aggregate(pods + [pods[0]], samples, True)
        self.assertEqual(
            (data["total"], data["sampled"], data["windows"]), (7, 7, ["15s"])
        )
        self.assertEqual(data["cpu"]["value"], 140)
        self.assertEqual(data["memory"]["value"], 14)
        self.assertEqual(data["cpu"]["percent"], 10)
        pods[0].spec.containers[0].resources.limits["cpu"] = "0"
        self.assertIsNone(aggregate(pods, samples, True)["cpu"]["percent"])
        del samples["ns", "1"]["containers"][0]["usage"]["memory"]
        data = aggregate(pods, samples, True)
        self.assertEqual(data["memory"]["samples"], 6)
        self.assertIsNone(data["memory"]["percent"])
        self.assertEqual(data["cpu"]["samples"], 7)
        with patch.object(settings, "agent_max_list_items", 2):
            self.assertEqual(aggregate(pods, samples, True)["cpu"]["samples"], 2)

    def test_unavailable_stale_and_no_pod(self):
        p = pod("a")
        for data in (
            aggregate([], {}, True),
            aggregate([p], {}, False),
            aggregate([p], {}, True),
        ):
            self.assertIsNone(data["cpu"]["value"])
            self.assertTrue(data["reason"])
        sample = item()
        sample["timestamp"] = (
            datetime.now(timezone.utc) - timedelta(hours=2)
        ).isoformat()
        self.assertEqual(aggregate([p], {("ns", "a"): sample}, True)["sampled"], 0)
        p.status.phase = "Pending"
        self.assertEqual(aggregate([p], {("ns", "a"): item()}, True)["running"], 0)
        self.assertEqual(quantity("1Gi", "memory"), 1024)

    def test_ownership(self):
        parent = entity("backend")

        def owned(n, kind, uid):
            return entity(n, NS(kind=kind, name=uid, uid=uid, controller=True))

        replicas = [
            owned("old", "Deployment", "backend"),
            owned("new", "Deployment", "backend"),
            owned("other", "Deployment", "old-uid"),
        ]
        pods = [
            owned("a", "ReplicaSet", "old"),
            owned("b", "ReplicaSet", "new"),
            owned("backend-other", "ReplicaSet", "other"),
            owned("db", "StatefulSet", "backend"),
        ]

        def page(values):
            return lambda *a, **kw: NS(items=values, metadata=None)

        with patch(
            "app.services.workload_monitor.make_instance_clients",
            return_value=(
                NS(list_namespaced_pod=page(pods)),
                NS(list_namespaced_replica_set=page(replicas)),
            ),
        ):
            self.assertEqual(related_pods(parent, "Deployment"), pods[:2])
            self.assertEqual(related_pods(parent, "StatefulSet"), pods[-1:])
        with (
            patch("app.services.platform_controllers.read", return_value=parent),
            self.assertRaises(LookupError),
        ):
            read_usage(
                None, NS(name="backend", uid="stale", namespace="ns", kind="Deployment")
            )

    def test_budget_and_fields(self):
        self.assertEqual(
            normalize("后端目前使用多少资源", []),
            ["cpu_limits", "cpu_usage", "memory_limits", "memory_usage"],
        )
        self.assertEqual(normalize("后端cpu限制", ["resources"]), ["cpu_limits"])
        self.assertEqual(
            normalize("前端实际运行镜像", ["runtime_image", "container_image"]),
            ["runtime_image"],
        )
        recent = [("assistant", "曾经\\n\\n第二段" * 400)] * 40
        for budget in (0, 120, 1200):
            with patch.object(settings, "agent_intent_history_tokens", budget):
                payload = json.loads(
                    route_messages(
                        "它们呢",
                        recent,
                        {},
                        business={"targets": [{"name": "backend", "secret": "bad"}]},
                        summary="摘要",
                    )[1].content
                )
                self.assertNotIn("bad", str(payload))
                self.assertEqual(payload["question"], "它们呢")
                if budget:
                    self.assertLessEqual(
                        count_object(
                            {
                                k: v
                                for k, v in payload.items()
                                if k not in ("question", "available")
                            }
                        ),
                        budget,
                    )
                else:
                    self.assertEqual(payload["recent"], [])

    def test_trace_metadata(self):
        from app.agent.monitoring import tool_evidence
        call = dict(name='list_platform_controllers',args=dict(page=2,limit=20,token='sk-private',names=['backend']))
        info = tool_evidence({},call,None,{})
        self.assertEqual(info['页码'],2)
        self.assertNotIn('private',str(info))
        call = dict(name='get_platform_controller_usage',args=dict(namespace='ns',name='frontend'))
        info = tool_evidence({},call,None,aggregate([pod('a')],{},False))
        self.assertEqual(info['目标'],['frontend'])
        self.assertIn('cpu 0/1',info['样本覆盖'])
        self.assertIn('不可用',info['指标状态'])
