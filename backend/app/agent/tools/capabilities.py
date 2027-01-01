import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Capability:
    domain: str
    fields: tuple[str, ...]
    paged: bool
    detail: bool
    target: str


DOMAINS = (
    ("controller|deployment|cronjob", "控制器"),
    ("storage", "存储"),
    ("pod|workload", "工作负载"),
    ("quota", "配额"),
    ("instance|workspace|available_images", "实例"),
    ("image_build", "镜像构建"),
    ("report", "历史报告"),
    ("knowledge", "知识库"),
    ("node", "节点"),
    ("cluster|namespace|kubernetes|prometheus", "集群"),
    ("user", "用户"),
    ("model", "模型服务"),
    ("operation|task", "后台任务"),
    ("error|log|event|diagnose", "日志诊断"),
)
FIELDS = {
    "get_platform_controller_usage": ("cpu_usage","memory_usage","cpu_utilization","memory_utilization"),
    "get_platform_controller_detail": (
        "cpu_requests","cpu_limits","memory_requests","memory_limits",
        "container_image",
        "runtime_image",
        "resources",
        "replicas",
        "schedule",
        "status",
    ),
    "list_platform_controllers": ("list", "status", "schedule", "replicas", "suspend"),
    "get_workload_pod_detail": ("status", "resources", "runtime_image","usage","cpu_usage","memory_usage","cpu_requests","cpu_limits","memory_requests","memory_limits"),
    "get_cluster_overview": ("status", "usage", "nodes"),
    "get_node_detail": ("status", "usage", "resources"),
    "list_storage_resources": ("list", "capacity", "status"),
    "get_storage_resource_detail": ("capacity", "status"),
    "get_platform_user_count": ("count",),
    "get_report_metrics": ("history", "usage"),
    "search_knowledge": ("document",),
}


def capability(tool):
    name = tool.name
    schema = tool.input_schema.model_fields
    domain = next(
        (label for pattern, label in DOMAINS if re.search(pattern, name)), "其他"
    )
    fields = tuple(
        k
        for k in ("logs", "events", "quota", "metrics", "owner", "list", "history")
        if k in name
    )
    target = next(
        (
            key
            for key in (
                "controller",
                "pod",
                "node",
                "instance",
                "storage",
                "user",
                "namespace",
                "image_build",
                "knowledge",
                "report",
                "cluster",
                "model",
                "operation",
                "task",
            )
            if key in name
        ),
        domain,
    )
    return Capability(
        domain,
        FIELDS.get(name, fields or ("status",)),
        {"page", "limit"} <= schema.keys(),
        "detail" in name,
        target,
    )
