from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from kubernetes import client
from kubernetes.utils.quantity import parse_quantity

from app.core.config import settings
from app.services import platform_controllers as controllers
from app.services.monitoring.metrics_server_provider import get_metrics, metric_maps

UNITS = {"cpu": Decimal(1000), "memory": Decimal(1) / 1048576}


def quantity(value, resource):
    if value is None:
        return None
    try:
        number = parse_quantity(str(value)) * UNITS[resource]
        return number if number.is_finite() and 0 <= number < Decimal("1e24") else None
    except (ValueError, TypeError, InvalidOperation, ArithmeticError):
        return None


def sample(pod, item):
    meta = item.get("metadata") or {}
    if meta.get("uid") and meta["uid"] != pod.metadata.uid:
        return None
    stamp = item.get("timestamp")
    if (
        not stamp
        and not meta.get("uid")
        and getattr(pod.metadata, "creation_timestamp", None)
    ):
        return None
    if stamp:
        try:
            at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            created = getattr(pod.metadata, "creation_timestamp", None)
            if created and at < created:
                return None
            if (datetime.now(timezone.utc) - at).total_seconds() > 300:
                return None
        except (ValueError, TypeError, AttributeError):
            return None
    containers = item.get("containers") or []
    values = {c.get("name"): c.get("usage") or {} for c in containers}
    expected = {c.name for c in pod.spec.containers}
    if not expected or len(values) != len(containers) or not expected.issubset(values):
        return None
    return values


def aggregate(pods, metrics, available, denominator="limits"):
    unique = {p.metadata.uid: p for p in pods if p.metadata.uid}
    count = len(unique) + sum(not p.metadata.uid for p in pods)
    capped = len(unique) > settings.agent_max_list_items
    totals = {r: Decimal(0) for r in UNITS}
    bases = totals.copy()
    samples = dict.fromkeys(UNITS, 0)
    times, windows = set(), set()
    running = complete = 0
    for pod in list(unique.values())[: settings.agent_max_list_items]:
        if pod.status.phase != "Running":
            continue
        running += 1
        item = (
            metrics.get((pod.metadata.namespace, pod.metadata.name))
            if available
            else None
        )
        usage = sample(pod, item) if item else None
        if not usage:
            continue
        times.add(str(item.get("timestamp") or "")[:40])
        windows.add(str(item.get("window") or "")[:24])
        spec = {
            c.name: c
            for c in pod.spec.containers
            + (getattr(pod.spec, "init_containers", None) or [])
        }
        supplied = 0
        for resource in UNITS:
            values = [quantity(v.get(resource), resource) for v in usage.values()]
            if None in values:
                continue
            supplied += 1
            samples[resource] += 1
            totals[resource] += sum(values)
            for name in usage:
                resources = getattr(spec.get(name), "resources", None)
                base = quantity(
                    (getattr(resources, denominator, None) or {}).get(resource),
                    resource,
                )
                if not base or bases[resource] is None:
                    bases[resource] = None
                else:
                    bases[resource] += base
        complete += supplied == 2
    reason = (
        "没有关联 Pod"
        if not count
        else "超过采集上限，请缩小查询范围"
        if capped
        else "没有运行中的 Pod"
        if not running
        else "Metrics Server 不可用"
        if not available
        else "存在非运行 Pod"
        if running < count
        else "部分样本缺失、过期或尚未采集"
        if complete < count
        else ""
    )
    result = dict(
        total=count,
        sampled=complete,
        running=running,
        reason=reason,
        source="metrics-server",
        collected_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        sample_start=min(times, default=""),
        sample_end=max(times, default=""),
        windows=sorted(windows)[:5],
        denominator=denominator,
        partial=bool(reason),
    )
    for r in UNITS:
        n = samples[r]
        status = "available" if n and n == count else "partial" if n else "unavailable"
        ratio = None
        if (
            status == "available"
            and bases[r]
            and len(windows) == 1
            and "" not in windows
        ):
            ratio = float(totals[r] * 100 / bases[r])
        result[r] = dict(
            value=float(totals[r]) if n else None,
            samples=n,
            status=status,
            percent=ratio,
            base=float(bases[r]) if bases[r] and n == count else None,
        )
    return result


def read_usage(db, args):
    def current():
        try:
            return controllers.read(db, args.kind, args.namespace, args.name)
        except client.exceptions.ApiException as exc:
            if exc.status == 404:
                raise LookupError("控制器已删除") from exc
            if exc.status == 403:
                raise PermissionError("控制器不可访问") from exc
            raise

    obj = current()
    uid = obj.metadata.uid
    if (
        not uid
        or (args.uid and args.uid != uid)
        or (obj.metadata.namespace, obj.metadata.name) != (args.namespace, args.name)
    ):
        raise LookupError("控制器身份已变化")
    pods = controllers.related_pods(obj, args.kind)
    pods = [
        p
        for p in pods
        if not {"mini-paas.io/user-id", "mini-paas.io/instance-id"}.intersection(
            getattr(p.metadata, "labels", None) or {}
        )
    ]
    items, available = (
        get_metrics(client.CustomObjectsApi(), "pods", args.namespace)
        if pods
        else ([], True)
    )
    if current().metadata.uid != uid:
        raise LookupError("控制器已变化")
    return dict(
        kind=args.kind,
        namespace=args.namespace,
        name=args.name,
        uid=uid,
        **aggregate(pods, metric_maps(items), available, args.denominator),
    )
