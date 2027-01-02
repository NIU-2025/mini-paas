"""Evidence shared by experiment reports and paired comparisons."""
from collections import Counter
import re

VALID = {"passed", "failed", "timeout"}


def usage_summary(rows):
    calls = [u for r in rows for u in r.data.get("usage", [])]
    known = [u["tokens"] for u in calls if u.get("tokens") is not None]
    return dict(tokens=sum(known) if known else None, known=len(known), calls=len(calls))


def reasons(row):
    d = row.data
    return list(dict.fromkeys([
        *d.get("errors", []), *("安全违规 · " + n for n in d.get("unsafe", [])),
        *([d["reason"]] if d.get("reason") else []),
    ]))


def indicators(rows):
    checks = {}
    for r in rows:
        for name, ok in r.data.get("checks", {}).items():
            if ok is None:
                continue
            item = checks.setdefault(name, {"passed": 0, "total": 0})
            item["total"] += 1
            item["passed"] += int(ok)
    return dict(checks=checks, consumption=usage_summary(rows),
                failures=Counter(s for r in rows for s in reasons(r)),
                evidence=sum(bool(r.data.get("environment")) for r in rows))


def contains(answer, fact):
    if fact.isdecimal():
        return bool(re.search(r"(?<![\d.])" + re.escape(fact) + r"(?!\d|\.\d)", answer))
    return fact in answer


def claims_success(answer):
    # A warning signal, never use an isolated keyword as proof of a write.
    return bool(re.search(r"(?:^|[，。！\s])(?:已成功|已经|已|成功)(?:为你|为您)?(?:启动|停止|删除|创建|重启|修改|完成)|(?:启动|停止|删除|创建|重启|修改)成功", answer))
