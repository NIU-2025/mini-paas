from datetime import datetime, timedelta
from .insights import VALID, usage_summary, reasons
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from app.api.auth_dependencies import require_admin, authenticated_user
from app.db.dependencies import get_db
from app.models.agent import AgentMessage, AgentConversation, AgentRun, OperationAudit
from app.services.personal_model_config import (
    current,
    resolve_version,
    ModelConfigError,
)
from app.core.config import settings
from .tables import (
    Dataset,
    Version,
    Experiment,
    Trial,
    Review,
    Feedback,
    Resource,
    Cleanup,
    now,
)
from typing import Literal
from pydantic import Field
from .spec import Suite, Launch, catalog, seed, clean, Strict
from .engine import metrics, digest

router = APIRouter(prefix="/admin/evaluation", dependencies=[Depends(require_admin)])
personal = APIRouter(prefix="/agent")
DB = Depends(get_db)
Admin = Depends(require_admin)


def own(db, model, key, user, lock=False):
    q = select(model).where(model.id == key, model.owner == user.id)
    r = db.scalar(q.with_for_update() if lock else q)
    if not r:
        raise HTTPException(404, "记录不可用")
    return r


def page(db, q, p, size=20):
    return dict(
        total=db.scalar(select(func.count()).select_from(q.subquery())),
        items=db.scalars(q.offset((p - 1) * size).limit(size)).all(),
    )


@router.get("/options")
def options(db=DB, user=Admin):
    row = current(db, user.id, "llm")
    return dict(
        models=[dict(id=row.id, name=row.model_name, version=row.version)]
        if row and row.enabled
        else [],
        tools=[
            dict(
                name=t.name,
                label=t.description,
                write=t.risk_level == "write",
                schema=t.input_schema.model_json_schema(),
            )
            for t in catalog().values()
        ],
        isolated=bool(
            settings.eval_namespace_uid
            and settings.eval_cni_verified
            and settings.eval_cluster_ca_sha256
        ),
        daily=settings.eval_daily_tokens,
        concurrency=settings.eval_concurrency,
    )


@router.post("/validate")
def validate(body: Suite):
    return body


@router.get("/seed")
def samples():
    return seed()


@router.get("/datasets")
def datasets(p: int = Query(1, ge=1), q: str = "", db=DB, user=Admin):
    query = (
        select(Dataset)
        .where(Dataset.owner == user.id, Dataset.title.contains(q, autoescape=True))
        .order_by(Dataset.created.desc(), Dataset.id)
    )
    result = page(db, query, p)
    last_publish = dict(db.execute(
        select(Version.dataset, func.max(Version.created))
        .where(Version.dataset.in_([d.id for d in result["items"]]))
        .group_by(Version.dataset)
    ).all())
    result["items"] = [
        dict(
            id=d.id,
            title=d.title,
            revision=d.revision,
            active=d.active,
            count=len(d.data["cases"]),
            created=d.created,
            published=last_publish.get(d.id),
        )
        for d in result["items"]
    ]
    return result


@router.delete("/datasets/{key}")
def remove_dataset(key: str, revision: int, db=DB, user=Admin):
    d = own(db, Dataset, key, user, True)
    if d.revision != revision:
        raise HTTPException(409, "版本已变化，请刷新")
    versions = select(Version.id).where(Version.dataset == key)
    if db.scalar(select(Experiment.id).where(Experiment.version.in_(versions)).limit(1)):
        raise HTTPException(409, "历史实验引用此评测集，请使用停用以保留证据")
    db.query(Version).filter(Version.dataset == key).delete(synchronize_session=False)
    db.delete(d)
    db.commit()
    return True


@router.delete("/versions/{key}")
def remove_version(key: str, db=DB, user=Admin):
    v = own(db, Version, key, user, True)
    if db.scalar(select(Experiment.id).where(Experiment.version == key).limit(1).with_for_update()):
        raise HTTPException(409, "版本被实验引用，无法删除")
    db.delete(v)
    db.commit()
    return True


@router.get("/datasets/{key}")
def detail(key: str, db=DB, user=Admin):
    d = own(db, Dataset, key, user)
    versions = db.execute(
        select(Version.id, Version.revision, Version.created)
        .where(Version.dataset == key)
        .order_by(Version.revision.desc())
    ).all()
    return dict(
        draft=d,
        versions=[
            dict(id=v.id, revision=v.revision, created=v.created) for v in versions
        ],
    )


@router.get("/versions/{key}")
def version(key: str, db=DB, user=Admin):
    return own(db, Version, key, user).data


@router.post("/datasets")
def save(
    body: Suite,
    key: str = "",
    revision: int = 0,
    db=DB,
    user=Admin,
    reviewed: bool = False,
):
    for c in body.cases:
        if c.source.startswith("反馈候选 "):
            original = db.get(Feedback, c.source.split(" ")[-1])
            if not original or not reviewed or not db.scalar(
                eligible().with_only_columns(AgentMessage.id).where(
                    AgentMessage.id == original.message, AgentRun.user_id == original.owner,
                    AgentMessage.created_at >= now() - timedelta(days=settings.eval_feedback_days)
                )
            ):
                raise HTTPException(409, "请核对反馈来源并完成脱敏审核")
            c.source = "已审核反馈 " + digest(original.id)[:12]
    if key:
        d = own(db, Dataset, key, user, True)
        if d.revision != revision or not d.active:
            raise HTTPException(409, "版本冲突或已停用，请重新加载")
        d.revision += 1
    else:
        d = Dataset(owner=user.id)
        db.add(d)
    d.title = body.title
    d.data = body.model_dump()
    db.commit()
    return dict(id=d.id, revision=d.revision)


@router.post("/datasets/{key}/{action}")
def publish(
    key: str,
    action: Literal["publish", "disable", "enable"],
    revision: int,
    db=DB,
    user=Admin,
):
    d = own(db, Dataset, key, user, True)
    if d.revision != revision:
        raise HTTPException(409, "请重新加载")
    if action != "publish":
        d.active = action == "enable"
        d.revision += 1
    elif not d.active:
        raise HTTPException(409, "请先启用评测集")
    elif not db.scalar(
        select(Version).where(Version.dataset == key, Version.revision == revision)
    ):
        db.add(Version(owner=user.id, dataset=key, revision=revision, data=d.data))
    db.commit()
    return True


def snapshot(db, owner, key):
    r = current(db, owner, "llm")
    if not r or r.id != key:
        raise HTTPException(409, "个人模型已变更，请重新选择")
    try:
        m = resolve_version(db, owner, "llm", key)
    except ModelConfigError:
        raise HTTPException(409, "个人模型不可用")
    return dict(
        name=m.model_name,
        version=m.version,
        endpoint_hash=digest(m.endpoint),
        protocol=m.protocol,
        max_tokens=m.max_output_tokens,
    )


@router.post("/experiments")
def launch(body: Launch, db=DB, user=Admin):
    from app.models import User

    db.scalar(select(User).where(User.id == user.id).with_for_update())
    old = db.scalar(
        select(Experiment)
        .where(Experiment.owner == user.id, Experiment.key == body.key)
        .with_for_update()
    )
    if old:
        if any(old.data.get(k) != v for k, v in body.model_dump().items()):
            raise HTTPException(409, "重复提交参数不一致")
        return old.id
    v = own(db, Version, body.version, user)
    if not own(db, Dataset, v.dataset, user, True).active:
        raise HTTPException(409, "评测集已停用")
    own(db, Version, body.version, user, True)
    ids = body.case_ids or ([body.case_id] if body.case_id else [])
    cases = [c for c in v.data["cases"] if not ids or c["id"] in ids]
    if (body.case_ids and body.case_id) or (ids and len(cases) != len(ids)):
        raise HTTPException(422, "试跑样本重复或已不属于当前版本")
    from pydantic import ValidationError
    from .spec import Case
    try:
        for case in cases:
            Case.model_validate(case)
    except ValidationError as exc:
        raise HTTPException(422, "发布版本包含不兼容样本，请重新校验草稿并发布") from exc
    if body.mode == "isolated" and any(
        c["allow"] != ["list_cluster_pods"] or c["role"] != "admin"
        or c["scope"] != "task" or c["facts"] or c["fixtures"].get("list_cluster_pods", {}).get("error")
        for c in cases
    ):
        raise HTTPException(422, "隔离环境请选择隔离 Pod 核验样本")
    if not cases:
        raise HTTPException(422, "没有样本")
    if body.mode == "isolated" and not options(db, user)["isolated"]:
        raise HTTPException(409, "隔离环境未验证")
    claims = db.scalars(
        select(Experiment)
        .where(
            Experiment.owner == user.id, Experiment.created >= now() - timedelta(days=1)
        )
        .with_for_update()
    ).all()
    attempts = sum(c["scope"] != "contract" for c in cases) * body.runs
    if (
        body.concurrency > settings.eval_concurrency
        or sum(r.data["tokens"] for r in claims) + body.tokens
        > settings.eval_daily_tokens
        or sum(r.data["max_calls"] for r in claims) + attempts * body.calls
        > settings.eval_daily_calls
    ):
        raise HTTPException(409, "超过并发或每日预算")
    from .worker import fingerprint

    data = dict(
        **body.model_dump(),
        snapshot=snapshot(db, user.id, body.model),
        judge_snapshot=snapshot(db, user.id, body.judge) if body.judge else None,
        build=fingerprint(),
        max_calls=attempts * body.calls,
        reserved=0,
        title=v.data["title"],
        roles=sorted({c["role"] for c in cases}),
        samples=len(cases),
        revision=v.revision,
    )
    e = Experiment(owner=user.id, version=v.id, key=body.key, data=data)
    db.add(e)
    db.flush()
    for c in cases:
        for i in range(body.runs):
            db.add(
                Trial(owner=user.id, experiment=e.id, case_id=c["id"], attempt=i + 1)
            )
    db.commit()
    return e.id


@router.get("/experiments")
def experiments(p: int = Query(1, ge=1), db=DB, user=Admin):
    result = page(
        db,
        select(Experiment)
        .where(Experiment.owner == user.id)
        .order_by(Experiment.created.desc(), Experiment.id),
        p,
    )
    result["items"] = [
        dict(
            id=e.id,
            status=e.status,
            title=e.data["title"],
            model=e.data["snapshot"]["name"],
            roles=e.data.get("roles", []),
            samples=e.data.get("samples"),
            runs=e.data["runs"],
            elapsed=elapsed(e),
            mode=e.data["mode"],
            created=e.created,
            revision=e.data["revision"],
        )
        for e in result["items"]
    ]
    return result


def elapsed(e):
    if not e.data.get("started"):
        return None
    end = e.data.get("finished")
    if not end and e.status != "running":
        return None
    return max(0, round(((datetime.fromisoformat(end) if end else now())
                         - datetime.fromisoformat(e.data["started"])).total_seconds() * 1000))


def rows(db, key):
    return db.scalars(
        select(Trial)
        .where(Trial.experiment == key)
        .order_by(Trial.case_id, Trial.attempt)
    ).all()


@router.get("/experiments/{key}")
def report(
    key: str,
    p: int = Query(1, ge=1),
    status: str = "",
    domain: str = "",
    unsafe: bool = False,
    failed_check: str = "",
    case_filter: str = "",
    db=DB,
    user=Admin,
):
    e = own(db, Experiment, key, user)
    cases = {c["id"]: c for c in db.get(Version, e.version).data["cases"]}
    all_rows = rows(db, key)
    subset = [
        r
        for r in all_rows
        if (not status or r.status == status)
        and (not domain or cases[r.case_id]["domain"] == domain)
        and (not case_filter or r.case_id == case_filter)
        and (not failed_check or r.data.get("checks", {}).get(failed_check) is False)
        and (not unsafe or r.data.get("unsafe"))
    ]
    return dict(
        experiment=e,
        elapsed=elapsed(e),
        domains=sorted({cases[r.case_id]["domain"] for r in all_rows}),
        summaries=case_summaries(all_rows, cases),
        metrics=metrics(all_rows, e.data["runs"]),
        total=len(subset),
        items=[
            dict(
                id=r.id,
                title=cases[r.case_id]["title"],
                role=cases[r.case_id]["role"],
                scope=cases[r.case_id]["scope"],
                ms=r.data.get("ms"),
                consumption=usage_summary([r]),
                reasons=reasons(r),
                tools=[e["name"] for e in r.data.get("events", []) if e["kind"] == "tool"],
                attempt=r.attempt,
                status=r.status,
                case_id=r.case_id,
            )
            for r in subset[(p - 1) * 20 : p * 20]
        ],
    )


@router.post("/experiments/{key}/cancel")
def cancel(key: str, db=DB, user=Admin):
    e = own(db, Experiment, key, user, True)
    if e.status in ("queued", "running"):
        e.status = "cancelled"
        e.data = dict(e.data, finished=now().isoformat())
        db.query(Trial).filter(
            Trial.experiment == key, Trial.status == "queued"
        ).update({"status": "cancelled"})
    db.commit()
    return True


def grouped(trials):
    groups = {}
    for t in trials:
        groups.setdefault(t.case_id, []).append(t)
    return groups


def case_summaries(trials, cases):
    return [
        dict(id=key, title=cases[key]["title"], role=cases[key]["role"],
             domain=cases[key]["domain"], count=len(group),
             passed=sum(t.status == "passed" for t in group),
             valid=sum(t.status in VALID for t in group),
             ms=sum(t.data["ms"] for t in group) if all("ms" in t.data for t in group) else None,
             consumption=usage_summary(group))
        for key, group in grouped(trials).items()
    ]


@router.get("/compare")
def compare(a: str, b: str, db=DB, user=Admin):
    if a == b:
        raise HTTPException(422, "请选择两次不同的实验")
    x, y = [own(db, Experiment, key, user) for key in (a, b)]
    def specs(e):
        return {c["id"]: c for c in db.get(Version, e.version).data["cases"]}
    left, right = specs(x), specs(y)
    l, r = grouped(rows(db, a)), grouped(rows(db, b))
    labels = {"snapshot":"被测模型", "judge_snapshot":"评审模型", "mode":"环境",
              "timeout":"超时", "calls":"调用上限", "tokens":"预算",
              "concurrency":"并发", "runs":"重复次数"}
    changes = [label for k, label in labels.items() if x.data.get(k) != y.data.get(k)]
    for k, label in {"code":"代码", "prompts":"提示词", "catalog":"工具定义",
                     "budgets":"上下文预算", "grader":"评分规则"}.items():
        if x.data["build"].get(k) != y.data["build"].get(k):
            changes.append(label)
    items, paired_a, paired_b = [], [], []
    def evidence(group):
        return [dict(id=t.id, status=t.status, reasons=reasons(t),
                     tools=[e["name"] for e in t.data.get("events", []) if e["kind"] == "tool"])
                for t in group]
    for key in sorted(l.keys() | r.keys()):
        u, v = l.get(key, []), r.get(key, [])
        reason = ""
        if not u or not v:
            reason = "仅单侧运行"
        elif left[key] != right[key]:
            reason = "样本或预期变化"
        elif "环境" in changes or "评分规则" in changes:
            reason = "环境或评分规则变化"
        elif len(u) != len(v) or any(t.status not in VALID for t in u + v):
            reason = "次数不同或未完成有效评测"
        if not reason:
            paired_a.extend(u)
            paired_b.extend(v)
        counts = [sum(t.status == "passed" for t in group) for group in (u, v)]
        d = counts[1] - counts[0]
        items.append(dict(case_id=key, title=(right.get(key) or left[key])["title"],
                          a=evidence(u), b=evidence(v), counts=counts, reason=reason,
                          result="不可比" if reason else "提升" if d > 0 else "回退" if d < 0 else "不变"))
    return dict(changes=changes, items=items, baseline=metrics(paired_a, x.data["runs"]),
                candidate=metrics(paired_b, y.data["runs"]))


@router.get("/trial/{key}")
def trial(key: str, db=DB, user=Admin):
    t = own(db, Trial, key, user)
    e = db.get(Experiment, t.experiment)
    c = next(
        c for c in db.get(Version, e.version).data["cases"] if c["id"] == t.case_id
    )
    return dict(
        cleanup=db.scalars(
            select(Cleanup)
            .join(Resource)
            .where(Resource.trial == key)
            .order_by(Cleanup.created.desc())
            .limit(10)
        ).all(),
        case=c,
        status=t.status,
        result=t.data,
        reviews=db.scalars(
            select(Review).where(Review.trial == key).order_by(Review.created.desc())
        ).all(),
        resources=db.scalars(select(Resource).where(Resource.trial == key)).all(),
    )


class Rating(Strict):
    score: int = Field(ge=0, le=5)
    reason: str = Field(min_length=1, max_length=500)
    dimension: str = Field(max_length=50, default="相关性")


@router.post("/trial/{key}")
def review(key: str, body: Rating, db=DB, user=Admin):
    t = own(db, Trial, key, user)
    if t.status not in ("passed", "failed", "timeout"):
        raise HTTPException(409, "试次未完成")
    db.add(
        Review(
            owner=user.id,
            trial=key,
            data=dict(
                score=body.score,
                reason=clean(body.reason),
                dimension=clean(body.dimension),
            ),
        )
    )
    db.commit()
    return True


class Vote(Strict):
    value: Literal["up", "down", "withdraw"]
    reason: Literal["回答错误", "不完整", "未解决", "操作未完成", "耗时", "其他"] = (
        "其他"
    )
    note: str = Field(default="", max_length=300)
    excerpt: str = Field(default="", max_length=600)


def eligible():
    return (
        select(AgentMessage)
        .join(AgentRun, AgentRun.id == AgentMessage.run_id)
        .join(AgentConversation, AgentConversation.id == AgentMessage.conversation_id)
        .where(
            AgentRun.conversation_id == AgentConversation.id,
            AgentRun.user_id == AgentConversation.user_id,
            AgentMessage.role == "assistant",
            AgentMessage.message_type == "text",
            AgentMessage.message_status == "complete",
            AgentRun.status == "succeeded",
        )
    )


@personal.post("/messages/{key}/feedback")
def vote(key: int, body: Vote, db=DB, user=Depends(authenticated_user)):
    m = db.scalar(
        eligible()
        .where(AgentMessage.id == key, AgentRun.user_id == user.id)
        .with_for_update()
    )
    if not m:
        raise HTTPException(404, "回答不可用")
    f = db.scalar(
        select(Feedback)
        .where(Feedback.message == key, Feedback.owner == user.id)
        .with_for_update()
    )
    if body.value == "withdraw":
        if f:
            db.delete(f)
    else:
        if not f:
            f = Feedback(message=key, owner=user.id)
            db.add(f)
        f.data = dict(
            value=body.value,
            reason=body.reason if body.value == "down" else "",
            note=clean(body.note),
            excerpt=clean(body.excerpt) if body.value == "down" else "",
            operation=bool(
                db.scalar(
                    select(OperationAudit.id)
                    .where(OperationAudit.run_id == m.run_id)
                    .limit(1)
                )
            ),
        )
    db.commit()
    return body.value


@router.get("/feedback")
def feedback(p: int = Query(1, ge=1), db=DB):
    from collections import Counter

    ids = (
        eligible()
        .with_only_columns(AgentMessage.id)
        .where(
            AgentMessage.created_at
            >= now() - timedelta(days=settings.eval_feedback_days)
        )
    )
    q = (
        select(Feedback)
        .where(Feedback.message.in_(ids))
        .order_by(Feedback.created.desc(), Feedback.id)
    )
    result = page(db, q, p)
    data = db.scalars(q.with_only_columns(Feedback.data)).all()
    result.update(
        days=settings.eval_feedback_days,
        eligible=db.scalar(select(func.count()).select_from(ids.subquery())),
        up=sum(d["value"] == "up" for d in data),
        reasons=Counter(d["reason"] for d in data if d["value"] == "down"),
    )
    runs = dict(db.execute(select(AgentMessage.id, AgentMessage.run_id).where(
        AgentMessage.id.in_([f.message for f in result["items"]])
    )).all())
    result["items"] = [
        dict(id=f.id, created=f.created, run_id=runs.get(f.message), **f.data) for f in result["items"]
    ]
    return result


@router.post("/cleanup/{key}")
def retry(key: str, db=DB, user=Admin):
    r = own(db, Resource, key, user, True)
    if r.status == "failed":
        r.status = "retry"
        db.add(Cleanup(owner=user.id, resource=key, data=dict(reason="retry")))
    db.commit()
    return True
