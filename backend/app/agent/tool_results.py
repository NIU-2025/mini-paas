"""Bounded model views. Never use these for authorization or mutation."""

from dataclasses import dataclass, field

from app.core.token_budget import BudgetError, count_object

EVIDENCE = {"search_knowledge", "get_report_metrics"}
LOGS = {
    "get_instance_logs",
    "get_kubernetes_component_logs",
    "get_workload_pod_logs",
    "get_pod_logs",
}
COLLECTIONS = (
    "items",
    "rows",
    "pods",
    "events",
    "lines",
    "logs",
    "nodes",
    "instances",
    "hits",
)


def coverage(data):
    obj = data if isinstance(data, dict) else {}
    if isinstance(obj.get("data"), (list, dict)) and not any(
        isinstance(obj.get(k), list) for k in COLLECTIONS
    ):
        return coverage(obj["data"])
    rows = (
        data
        if isinstance(data, list)
        else next((obj[k] for k in COLLECTIONS if isinstance(obj.get(k), list)), None)
    )
    if rows is None:
        if obj.get("truncated") and obj.get("returned") == 0:
            return dict(total=obj.get("total"), returned=0)
        return {}
    total = obj.get("total")
    if type(total) is not int or total < 0:
        total = None
    return dict(
        total=total,
        returned=len(rows),
        omitted=max(0, total - len(rows)) if total is not None else None,
        page=obj.get("page"),
        has_more=obj.get("has_more"),
    )


def describe(result):
    data = result.get("data")
    obj = data if isinstance(data, dict) else {}
    code = (result.get("error") or {}).get("code")
    state = obj.get("status")
    cov = coverage(data)
    execution = result.get("execution_status") or (
        "succeeded"
        if result.get("ok")
        else {
            "FORBIDDEN": "denied",
            "TOOL_TIMEOUT": "timeout",
            "CANCELLED": "cancelled",
        }.get(code, "failed")
    )
    if state == "forbidden":
        execution = "denied"
    nested = obj.get("data") if isinstance(obj.get("data"), dict) else {}
    if not result.get("ok") or state in ("unavailable", "forbidden"):
        status = "unavailable"
    elif (
        nested.get("truncated")
        or obj.get("truncated")
        or obj.get("partial")
        or state == "partial"
        or cov.get("has_more")
        or cov.get("omitted")
    ):
        status = "partial"
    elif state in ("no_match", "no_data", "not_applicable", "unknown"):
        status = state
    elif data is None:
        status = "unknown"
    elif cov.get("returned") == 0 and (
        isinstance(data, list) or any(k in obj for k in ("items", "rows", "hits"))
    ):
        status = "no_data"
    else:
        status = "complete"
    return dict(execution_status=execution, data_status=status, coverage=cov)


def compact_read(result, budget):
    from app.agent.tools.dispatcher import bounded_token_result

    try:
        view = bounded_token_result(result, budget)
        data = view["data"]
        old = coverage(result["data"])
        new = coverage(data)
        if new:
            data.update(
                returned=new["returned"],
                omitted_from_batch=old["returned"] - new["returned"],
            )
            if "omitted" in data:
                data["omitted"] = new["omitted"]
            if count_object(view) > budget:
                view = bounded_token_result(view, budget)
                data = view["data"]
                data["returned"] = coverage(data)["returned"]
                data["omitted_from_batch"] = old["returned"] - data["returned"]
                if "omitted" in data:
                    data["omitted"] = coverage(data)["omitted"]
        if count_object(view) <= budget and (
            not old or coverage(data)["returned"] or not old["returned"]
        ):
            return view, "trimmed"
    except BudgetError as exc:
        if exc.code != "TOOL_BUDGET_EXCEEDED":
            raise
    data = result.get("data")
    name = result.get("tool_name")
    # Only discard explicitly optional fields. Preserve all identity and metric fields.
    if isinstance(data, dict):
        if isinstance(data.get("data"), (dict, list)) and coverage(data):
            inner = data["data"]
            nested = {"items": inner} if isinstance(inner, list) else inner
            wrapper = dict(result, data=dict(data, truncated=True, data={}))
            room = budget - count_object(wrapper) - 16
            try:
                slim = bounded_token_result({"data": nested}, room)["data"]
                wrapper["data"]["data"] = slim
                if coverage(slim).get("returned") and count_object(wrapper) <= budget:
                    return wrapper, "trimmed"
            except BudgetError:
                pass
        projected = dict(data, truncated=True)
        nested = projected.get("data")
        if isinstance(nested, dict):
            nested = projected["data"] = dict(nested)
        else:
            nested = projected
        view = dict(result, data=projected)
        if name in LOGS:
            for key in ("logs", "text", "content", "log"):
                value = nested.get(key)
                if not isinstance(value, str) or not value:
                    continue
                lo, hi = 0, min(len(value), budget * 8)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    nested.update(
                        {key: value[-mid:], "omitted_prefix_chars": len(value) - mid}
                    )
                    if count_object(view) <= budget:
                        lo = mid
                    else:
                        hi = mid - 1
                if lo:
                    nested.update(
                        {key: value[-lo:], "omitted_prefix_chars": len(value) - lo}
                    )
                    return view, "log_tail"
        if name in {
            "get_instance_detail",
            "get_platform_controller_detail",
            "get_workload_pod_detail",
            "get_node_detail",
        }:
            projected["omitted_fields"] = []
            for key in ("annotations", "labels", "description", "events", "history"):
                if key in nested:
                    nested.pop(key)
                    projected.setdefault("omitted_fields", []).append(key)
                    if count_object(view) <= budget:
                        return view, "projection"
    stub = dict(
        ok=False,
        tool_name=name,
        execution_status="succeeded",
        data_status="unavailable",
        data={"truncated": True},
        error={"code": "RESULT_TOO_LARGE"},
    )
    cov = coverage(data)
    if cov:
        stub["data"].update(
            total=cov["total"], returned=0, omitted_from_batch=cov["returned"]
        )
    if count_object(stub) > budget:
        raise BudgetError(
            "TOOL_BUDGET_EXCEEDED",
            "工具结果最小提示仍超过预算，请减少同时查询的对象。",
            trigger_location="bounded_token_result",
            scope="single_tool",
            actual_tokens=count_object(result),
            limit_tokens=budget,
            minimum_tokens=count_object(stub),
            reason="required_fields",
        )
    return stub, "placeholder"


def allocate(results, reads, limit, record, *, protect=False):
    views = list(results)
    sizes = {
        i: count_object(r)
        for i, r in enumerate(results)
        if r.get("tool_name") not in EVIDENCE
    }
    remaining = limit
    order = sorted(
        sizes, key=lambda i: (bool(results[i].get("ok")), sizes[i], reads[i]["id"])
    )
    for pos, i in enumerate(order):
        item = results[i]
        share = remaining // (len(order) - pos) if item.get("ok") else remaining
        if sizes[i] > share:
            if protect or not item.get("ok"):
                raise BudgetError(
                    "TOOL_BUDGET_EXCEEDED",
                    "必要工具结果超限，已停止操作，请缩小范围。",
                    trigger_location="bounded_token_result",
                    scope="single_tool",
                    reason="required_fields",
                    actual_tokens=sizes[i],
                    limit_tokens=share,
                    batch_limit=limit,
                    tool=item.get("tool_name"),
                )
            try:
                views[i], reason = compact_read(item, share)
            except BudgetError as exc:
                from app.agent.accounting import identifier

                exc.measurement.update(
                    tool=identifier(reads[i].get("name") or item.get("tool_name")),
                    tool_call_id=identifier(reads[i]["id"]),
                    batch_limit=limit,
                )
                raise
            record(
                i,
                dict(
                    category="TOOL_BUDGET_EXCEEDED",
                    measurement_version=1,
                    encoding="cl100k_base",
                    trigger_location="bounded_token_result",
                    scope="single_tool",
                    actual_tokens=sizes[i],
                    limit_tokens=share,
                    excess_tokens=sizes[i] - share,
                    batch_limit=limit,
                    after_tokens=count_object(views[i]),
                    reason=reason,
                    **coverage(views[i].get("data")),
                ),
            )
        remaining -= count_object(views[i])
    return views


@dataclass
class Outcome:
    useful: bool = False
    missing: bool = False
    denied: bool = False
    blocked: bool = False
    notices: list = field(default_factory=list)

    def observe(self, item):
        info = describe(item)
        cov = info["coverage"]
        status = info["data_status"]
        name = item.get("tool_name")
        if info["execution_status"] == "denied":
            self.denied = True
            self.notices.append("权限不足，已停止相关查询。")
            return
        if status in ("unavailable", "unknown", "partial"):
            self.missing = True
            message = (
                "未取得足够详情，请缩小范围后重试。"
                if status != "partial"
                else "数据不完整，请缩小范围或继续查询。"
            )
            if (item.get("error") or {}).get("code") == "RESULT_TOO_LARGE":
                message = "结果过大，未取得详情，请缩小范围重试。"
            if cov or isinstance(item.get("data"), dict) and "returned" in item["data"]:
                total = cov.get(
                    "total",
                    item["data"].get("total")
                    if isinstance(item["data"], dict)
                    else None,
                )
                message = (
                    f"共 {total} 项" if total is not None else "总数未知"
                ) + f"，本次返回 {cov.get('returned', 0)} 项，请缩小范围或继续查询。"
            if cov.get("page") is not None:
                message += "分页不是原子快照，数据可能变化。"
            if (
                name in LOGS
                and status == "partial"
                and (item.get("data") or {}).get("truncated")
            ):
                message = "日志仅显示尾部，前文已省略，请缩短查询窗口。"
            if name in EVIDENCE:
                message = (
                    "检索范围不完整，仅以实际返回的证据为准。"
                    if status == "partial"
                    else "未取得可靠证据，请稍后重试。"
                )
            from app.agent.accounting import identifier

            labels = {
                "search_knowledge": "知识检索",
                "get_report_metrics": "报告检索",
                "list_my_instances": "实例列表",
                "get_platform_controller_usage": "控制器用量",
                "list_available_images": "可用镜像",
                "get_instance_detail": "实例详情",
                "list_cluster_pods": "Pod 列表",
            }
            label = (
                "日志" if name in LOGS else labels.get(name, identifier(name) or "查询")
            )
            self.notices.append(f"{label} · {message}")
        if status not in ("unavailable", "unknown"):
            self.useful = True

    def status(self, plan, health):
        if self.denied or self.blocked or plan.business_status == "失败":
            return "failed"
        if not self.useful and self.missing and not plan.rows and not plan.details:
            return "failed"
        if (
            plan.business_status == "部分完成"
            or (not plan.controlled or plan.mixed)
            and (self.missing or health.get("compressed"))
        ):
            return "partial" if self.useful or plan.rows or plan.details else "failed"
        return "succeeded"
