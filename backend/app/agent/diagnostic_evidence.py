import re

ACTIONS = {
    "router_rules": "意图分类异常，改用本地规则",
    "router_all": "未确定分类，保留候选领域",
    "summary_fallback": "摘要生成失败，保留原历史",
    "knowledge_planner_fallback": "补充检索规划失败，停止追加检索",
    "evidence_fallback": "证据筛选失败，沿用已有候选",
}
QUALITY = {
    "PROM_TIMEOUT": (
        "Prometheus",
        "采集目标请求超时",
        "无法确认采集目标健康",
        "核对 Prometheus 响应耗时",
    ),
    "PROM_NETWORK": (
        "Prometheus",
        "连接或传输失败",
        "无法确认采集目标健康",
        "核对监控服务连通性",
    ),
    "PROM_UNAVAILABLE": (
        "Prometheus",
        "采集目标数据不可用",
        "无法确认采集目标健康",
        "核对采集目标接口",
    ),
    "METRICS_MISSING": (
        "Metrics Server",
        "当前指标不可用",
        "无法确认实时用量",
        "核对 Pod 状态和指标采集",
    ),
    "METRICS_PARTIAL": (
        "Metrics Server",
        "指标样本不完整",
        "只能使用部分样本",
        "核对缺失样本",
    ),
    "RETRIEVAL_MISSING": (
        "知识检索",
        "检索数据不可用",
        "无法提供本轮检索依据",
        "核对召回步骤",
    ),
    "RERANK_FAILED": ("重排序", "重排序不可用", "排序未经重排", "核对重排服务"),
    "RERANK_ABSENT": ("重排序", "未配置重排序服务", "排序未经重排", "核对个人重排配置"),
    "RECALL_PARTIAL": (
        "知识检索",
        "召回通道不完整",
        "部分召回结果可能缺失",
        "核对向量和全文召回步骤",
    ),
    "DATA_MISSING": ("业务工具", "数据不可用", "无法确认目标数据", ""),
    "DATA_PARTIAL": ("业务工具", "来源数据不完整", "仅部分信息可用", ""),
}
FALLBACK = {
    "RERANK_FAILED": "沿用召回顺序",
    "RERANK_ABSENT": "沿用召回顺序",
    "RECALL_PARTIAL": "使用可用通道的检索结果",
}


def quality(tool, data):
    if not isinstance(data, dict):
        return
    status = data.get("status")
    if tool == "get_platform_controller_usage" and data.get("partial"):
        return (
            "METRICS_PARTIAL"
            if any((data.get(r) or {}).get("samples") for r in ("cpu", "memory"))
            else "METRICS_MISSING"
        )
    if status == "unavailable":
        if tool == "get_prometheus_targets_health":
            code = data.get("reason_code")
            return (
                code if code in ("PROM_TIMEOUT", "PROM_NETWORK") else "PROM_UNAVAILABLE"
            )
        return "RETRIEVAL_MISSING" if tool == "search_knowledge" else "DATA_MISSING"
    if tool == "search_knowledge" and data.get("hits"):
        if data.get("rerank_status") == "unavailable":
            return "RERANK_FAILED"
        if data.get("rerank_status") == "not_configured":
            return "RERANK_ABSENT"
        if status == "degraded" and data.get("retrieval_mode") in ("dense", "bm25"):
            return "RECALL_PARTIAL"
    if status in ("degraded", "partial") or data.get("partial"):
        return "DATA_PARTIAL"


def project(stage, raw):
    raw = raw if isinstance(raw, dict) else {}
    result = {}
    executions = dict(succeeded="成功",failed="失败",timeout="超时",denied="被拒绝",cancelled="取消")
    states = dict(complete="完整",partial="部分可用",unavailable="不可用",no_data="为空",
                  no_match="无匹配",not_applicable="不适用",unknown="未知")
    if str(raw.get("execution_status")) in executions and str(raw.get("data_status")) in states:
        cov = raw.get("coverage")
        result["result_data"] = dict(execution=executions[raw["execution_status"]],status=states[raw["data_status"]])
        if isinstance(cov,dict):
            result["result_data"].update({k:v for k,v in cov.items() if k in ("returned","total","omitted") and type(v) is int and v>=0})
    b = raw.get("budget")
    if isinstance(b, dict) and b.get("measurement_version") == 1:
        safe = {
            k: v
            for k, v in b.items()
            if k
            in (
                "returned", "total", "omitted", "compressed_count",
                "actual_tokens",
                "limit_tokens",
                "excess_tokens",
                "minimum_tokens",
                "before_tokens",
                "after_tokens",
                "input_limit",
                "safety_margin",
                "batch_limit",
                "measurement_version",
            )
            and type(v) is int
            and v >= 0
        }
        for k in (
            "category",
            "scope",
            "encoding",
            "trigger_location",
            "reason",
            "tool",
            "tool_call_id",
        ):
            v = b.get(k)
            if (
                isinstance(v, str)
                and re.fullmatch("[A-Za-z0-9_-]{1,128}", v)
                and not v.lower().startswith(("sk-", "pk-"))
            ):
                safe[k] = v
        result["budget"] = safe
    code = raw.get("quality_code")
    if isinstance(code, str) and code in QUALITY:
        dependency, fact, impact, check = QUALITY[code]
        result["quality"] = dict(
            code=code,
            dependency=dependency,
            fact=fact,
            impact=impact,
            check=check,
            action=FALLBACK.get(code),
        )
    if stage in ACTIONS:
        result["fallback_action"] = ACTIONS[stage]
    return result
