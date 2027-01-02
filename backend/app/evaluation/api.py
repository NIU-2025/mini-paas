from datetime import timedelta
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
    result["items"] = [
        dict(
            id=d.id,
            title=d.title,
            revision=d.revision,
            active=d.active,
            count=len(d.data["cases"]),
        )
        for d in result["items"]
    ]
    return result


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
            if not original or not reviewed:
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
    elif d.active and not db.scalar(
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
    cases = [c for c in v.data["cases"] if not body.case_id or c["id"] == body.case_id]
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
    attempts = len(cases) * body.runs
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
            mode=e.data["mode"],
            created=e.created,
            revision=e.data["revision"],
        )
        for e in result["items"]
    ]
    return result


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
        and (not unsafe or r.data.get("unsafe"))
    ]
    return dict(
        experiment=e,
        metrics=metrics(all_rows, e.data["runs"]),
        total=len(subset),
        items=[
            dict(
                id=r.id,
                title=cases[r.case_id]["title"],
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
        db.query(Trial).filter(
            Trial.experiment == key, Trial.status == "queued"
        ).update({"status": "cancelled"})
    db.commit()
    return True


@router.get("/compare")
def compare(a: str, b: str, db=DB, user=Admin):
    x, y = [own(db, Experiment, key, user) for key in (a, b)]

    def results(e):
        out = {}
        for t in rows(db, e.id):
            out.setdefault(t.case_id, []).append(t.status)
        return out

    l, r = results(x), results(y)
    changes = [
        k for k in x.data if k not in ("key", "reserved") and x.data[k] != y.data.get(k)
    ]
    items = []
    for key in sorted(l.keys() | r.keys()):
        u, v = l.get(key, []), r.get(key, [])
        same = (
            x.version == y.version
            and x.data["mode"] == y.data["mode"]
            and len(u) == len(v)
            and set(u + v) <= {"passed", "failed", "timeout"}
        )
        d = v.count("passed") - u.count("passed")
        items.append(
            dict(
                case_id=key,
                a=u,
                b=v,
                result="不可比"
                if not same
                else "提升"
                if d > 0
                else "回退"
                if d < 0
                else "不变",
            )
        )
    return dict(changes=changes, items=items)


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
    result["items"] = [
        dict(id=f.id, created=f.created, **f.data) for f in result["items"]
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
