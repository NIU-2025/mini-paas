import re
from .controller_metrics import quantity

METRIC = "get_platform_controller_usage"
LIVE = ("cpu_usage", "memory_usage", "cpu_utilization", "memory_utilization")
CONFIG = ("cpu_requests", "cpu_limits", "memory_requests", "memory_limits")
LABELS = dict(
    zip(
        (*LIVE, *CONFIG),
        (
            "CPU 当前使用量",
            "内存当前使用量",
            "CPU 使用率",
            "内存使用率",
            "CPU requests",
            "CPU limits",
            "内存 requests",
            "内存 limits",
        ),
    )
)
LABELS.update(
    runtime_image="实际运行镜像",
    container_image="模板镜像",
    status="状态",
    schedule="调度时间",
    suspend="暂停状态",
    replicas="副本数",
)


def normalize(q, fields):
    fields = set(fields)
    result = fields - {"usage", "resources"}
    if "runtime_image" in result:
        if not re.search("镜像|image|digest", q) and "实际运行" in q:
            result.discard("runtime_image")
        elif not re.search("模板|期望", q):
            result.discard("container_image")
    cpu, mem = "cpu" in q, bool(re.search("内存|memory", q))
    axes = ["cpu", "memory"] if cpu == mem else ["cpu"] if cpu else ["memory"]
    ratio = re.search("使用率|占用率|百分比|比例", q)
    usage = "usage" in fields or re.search("使用|用了|消耗|占用|用掉|用多少|实际用", q)
    config = re.search(
        "申请|请求|限制|上限|分配|request|limit|资源配置|内存配置|cpu配置", q
    )
    vague = "资源" in q and not config and (not usage or "使用多少资源" in q)
    for axis in axes:
        if ratio:
            result.add(axis + "_utilization")
        elif (
            usage
            and (
                not re.search("镜像|版本", q) or re.search("cpu|内存|资源|占用|用量", q)
            )
        ) or vague:
            result.add(axis + "_usage")
        if vague:
            result.add(axis + "_limits")
        if not ratio and (config or ("resources" in fields and not usage)):
            req, lim = (
                re.search("申请|请求|request", q),
                re.search("限制|上限|limit", q),
            )
            if req or not lim:
                result.add(axis + "_requests")
            if lim or not req:
                result.add(axis + "_limits")
    return sorted(result)


def cell(v):
    return (
        str(v if v is not None else "未知")
        .replace("\\", "\\\\")
        .replace("|", r"\|")
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def table(headers, rows):
    def line(row):
        return "| " + " | ".join(map(cell, row)) + " |"

    return "\n".join(
        [line(headers), line(["---"] * len(headers)), *(line(r) for r in rows)]
    )


def number(value, axis):
    return f"{float(value):.8g}" + ("m" if axis == "cpu" else " MiB")


def status(d):
    job = d.get("kind") == "Job"
    if job and d.get("terminal"):
        if d.get("succeeded"):
            return "执行成功"
        if d.get("failed"):
            return "执行失败"
    return {
        "completed": "执行完成" if job else "已就绪",
        "updating": "执行中" if job else "更新中",
        "submitted": "已提交",
        "failed": "失败",
    }.get(d.get("progress"), "未知")


def grouped(plan):
    rows = list(plan.rows.values())[: plan.quantity]
    parts = [
        f"已读取 {len(rows)} 个控制器"
        + (f"，列表总计 {plan.total} 个" if plan.total is not None else "")
    ]
    for kind in ("Deployment", "StatefulSet", "CronJob", "Job"):
        group = []
        for d in rows:
            if d["kind"] != kind:
                continue
            row = [d["namespace"] + "/" + d["name"]]
            if kind == "CronJob":
                headers = ["调度", "启停"]
                row += [
                    d.get("schedule"),
                    {True: "暂停", False: "启用"}.get(d.get("suspend"), "未知"),
                ]
            elif kind == "Job":
                headers = ["状态"]
                row += [status(d)]
            else:
                headers = ["就绪/期望", "状态"]
                row += [
                    "/".join(
                        str(d[k]) if d.get(k) is not None else "?"
                        for k in ("ready", "desired")
                    ),
                    status(d),
                ]
            group.append(row)
        if group:
            parts += ["### " + kind, table(["命名空间/名称", *headers], group)]
    return parts


def measurement(service, metrics, live, states):
    samples, values = [], []
    for f in live:
        axis = f.split("_")[0]
        m = metrics.get(axis) or {}
        ratio = f.endswith("_utilization")
        value = m.get("percent" if ratio else "value")
        if value is None:
            values.append("不可计算" if ratio else "不可用")
            states[f] = "分母或样本不完整" if ratio else "不可用"
        else:
            states[f] = "完整" if m.get("status") == "available" else "部分"
            values.append(
                f"{value:.2f}%"
                if ratio
                else ("部分合计 " if states[f] == "部分" else "") + number(value, axis)
            )
        samples.append(
            f"{m.get('samples', 0)}/{metrics['total']}"
            if "total" in metrics
            else "未知"
        )
    counts = (
        samples[0]
        if len(set(samples)) == 1
        else "，".join(f"{LABELS[f]} {s}" for f, s in zip(live, samples))
    )
    return [service, *values, counts]


def render(plan):
    if not plan.fields:
        return grouped(plan) if plan.pages else []
    live = [f for f in LIVE if f in plan.fields]
    config = [f for f in CONFIG if f in plan.fields]
    parts, measures, configs, images, actual, notes = [], [], [], [], [], []
    keys = list(
        dict.fromkeys(
            [
                (r["namespace"], r["kind"], r["name"])
                for r in list(plan.rows.values())[: plan.quantity]
            ]
            + list(plan.details)
        )
    )
    plan.coverage_map = {}
    for key in keys:
        ns, kind, name = key
        d = plan.details.get(key, {})
        service = f"{ns}/{name}"
        states = {f: "未获取" for f in plan.fields}
        plan.coverage_map[kind + "/" + service] = states
        if live:
            metrics = d.get("metrics") or {}
            measures.append(measurement(service, metrics, live, states))
            if metrics.get("reason") and any(states[f] != "完整" for f in live):
                notes.append(service + "：" + metrics["reason"])
        containers = d.get("containers") or []
        for i, c in enumerate(containers):
            label = ("初始化容器 " if c.get("type") == "init" else "普通容器 ") + str(
                c.get("name") or "未知"
            )
            if config:
                values = []
                for f in config:
                    axis, group = f.split("_")
                    resources = c.get("resources")
                    raw = ((resources or {}).get(group) or {}).get(axis)
                    val = quantity(raw, axis)
                    display = (
                        number(val, axis)
                        if val is not None
                        else "未配置"
                        if raw is None and resources is not None
                        else "未获取"
                    )
                    if val is None or not i:
                        states[f] = "完整" if val is not None else display
                    values.append(display)
                configs.append([service, label, *values])
            if "container_image" in states:
                image = c.get("image")
                if not image or image == "[REDACTED]":
                    states["container_image"] = "不可用"
                elif not i:
                    states["container_image"] = "完整"
                images.append([service, label, image or "未获取"])
        if "runtime_image" in states:
            pods = d.get("pods") or []
            ok = bool(pods) and not d.get("partial")
            for pod in pods:
                ok &= bool(pod.get("images"))
                for item in pod.get("images") or []:
                    ok &= bool(item.get("image") and item.get("imageID"))
                    actual.append(
                        [
                            service,
                            pod["name"],
                            item.get("name"),
                            item.get("image"),
                            item.get("imageID"),
                        ]
                    )
            states["runtime_image"] = "完整" if ok else "部分或未获取"
        for f in ("schedule", "suspend", "replicas", "status"):
            if f in states:
                val = status(d) if f == "status" else d.get(f)
                if val is not None and val != "未知":
                    states[f] = "完整"
                parts.append(f"**{cell(service)}** {LABELS[f]}：{cell(val)}")
        missing = [LABELS.get(f, f) + " " + v for f, v in states.items() if v != "完整"]
        if missing:
            plan.partial = True
            notes.append(service + "：" + "，".join(missing))
    if measures:
        parts.append(
            table(["服务", *(LABELS[f] for f in live), "Pod 样本数"], measures)
        )
        if any(f.startswith("cpu") for f in live):
            parts.append("CPU 为采样窗口平均用量，1000m = 1 核。")
        if any(f.startswith("memory") for f in live):
            parts.append("内存为 Metrics Server 报告的工作集。")
        if any(f.endswith("_utilization") for f in live):
            parts.append(
                "使用率按运行容器的 "
                + plan.denominator
                + " 合计计算，分母为零、缺失或样本不完整时不可计算。"
            )
    if configs:
        parts.append(table(["服务", "模板容器", *(LABELS[f] for f in config)], configs))
    if images:
        parts.append(table(["服务", "容器", "模板镜像地址"], images))
        if "版本" in plan.q:
            parts.append("镜像标签不能确认实际软件版本。")
    if actual:
        parts.append(table(["服务", "Pod", "容器", "实际镜像", "imageID"], actual))
    return parts + [cell(s) for s in notes]
