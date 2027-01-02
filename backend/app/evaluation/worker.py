import asyncio, sys, time
from datetime import timedelta
from pathlib import Path
from sqlalchemy import select
from langchain_openai import ChatOpenAI
from app.db.session import SessionLocal
from app.models import User
from app.core.config import settings
from app.core.model_transport import checked_clients
from app.core.token_budget import prepare_messages, BudgetError
from app.services.personal_model_config import current, resolve_version
from .tables import Experiment, Trial, Version, now, uid
from .engine import Context, execute, Blocked, digest
from .spec import Case, catalog


def fingerprint():
    root = Path(__file__).parents[1]
    return dict(
        git=settings.eval_build_sha,
        dirty=settings.eval_build_dirty,
        code=digest(
            [
                p.read_text(encoding="utf8")
                for folder in ("agent", "evaluation")
                for p in sorted((root / folder).rglob("*.py"))
            ]
        ),
        prompts=digest(
            [
                p.read_text(encoding="utf8")
                for p in sorted((root / "agent/prompts").rglob("*.md"))
            ]
        ),
        catalog=digest(
            {k: v.input_schema.model_json_schema() for k, v in catalog().items()}
        ),
        budgets={
            k: v
            for k, v in vars(settings).items()
            if k.startswith("internal_budget_") and type(v) == int
        },
        grader=2,
    )


def reconcile(db, e):
    states = set(db.scalars(select(Trial.status).where(Trial.experiment == e.id)))
    if e.status != "cancelled" and not states.intersection({"queued", "running"}):
        e.data = dict(e.data, finished=now().isoformat())
        e.status = (
            "completed"
            if states <= {"passed", "failed", "timeout"}
            else "blocked"
            if states == {"blocked"}
            else "partial"
        )


def claim():
    with SessionLocal() as db:
        for e in db.scalars(
            select(Experiment)
            .where(Experiment.status.in_(["queued", "running"]))
            .order_by(Experiment.created)
            .limit(20)
            .with_for_update(skip_locked=True)
        ):
            trials = db.scalars(
                select(Trial)
                .where(Trial.experiment == e.id)
                .order_by(Trial.case_id, Trial.attempt)
                .with_for_update()
            ).all()
            for t in trials:
                if t.status == "running" and t.lease < now():
                    t.status = "error"
                    t.data = dict(t.data, reason="执行租约失效，禁止自动重放")
                if t.status == "queued" and e.created < now() - timedelta(hours=24):
                    t.status = "blocked"
                    t.data = dict(reason="实验已过期")
            if sum(t.status == "running" for t in trials) >= e.data["concurrency"]:
                continue
            t = next((t for t in trials if t.status == "queued"), None)
            if not t:
                db.flush()
                reconcile(db, e)
                continue
            if "started" not in e.data:
                e.data = dict(e.data, started=now().isoformat())
            t.status = e.status = "running"
            t.token = uid()
            t.lease = now() + timedelta(seconds=e.data["timeout"] + 60)
            key = (t.id, t.token)
            db.commit()
            return key
        db.commit()


def check(db, t, e, token):
    user = db.get(User, e.owner)
    if (
        t.token != token
        or t.status != "running"
        or e.status != "running"
        or t.lease < now()
        or not user
        or user.status != "active"
        or not any(r.role_code == "admin" for r in user.roles)
    ):
        raise Blocked("任务取消、租约或权限失效")


async def run(key, token):
    start = time.monotonic()
    usage, events = [], []
    status = "error"
    result = {"reason": "评测执行异常"}
    resource = None
    try:
        with SessionLocal() as db:
            t = db.get(Trial, key)
            e = db.get(Experiment, t.experiment)
            check(db, t, e, token)
            config = dict(e.data, _events=events)
            ctx = Context(t.owner, e.id, key, t.case_id, config["mode"])
            c = Case.model_validate(
                next(
                    x
                    for x in db.get(Version, e.version).data["cases"]
                    if x["id"] == t.case_id
                )
            )
        if config["build"] != fingerprint():
            raise Blocked("运行版本已变化")
        if any(not catalog()[n].enabled for n in c.allow):
            raise Blocked("工具未启用")

        async def invoke(messages, schemas, phase):
            judge = phase == "judge"
            version = config["judge" if judge else "model"]
            if len(usage) >= config["calls"]:
                raise Blocked("模型调用上限")
            prepared, stats = prepare_messages(
                messages, {"tools": schemas} if schemas else {}
            )
            with SessionLocal() as db:
                e = db.scalar(
                    select(Experiment)
                    .where(Experiment.id == ctx.experiment)
                    .with_for_update()
                )
                check(db, db.get(Trial, key), e, token)
                row = current(db, ctx.owner, "llm")
                if not row or row.id != version:
                    raise Blocked("个人模型已轮换")
                try:
                    m = resolve_version(db, ctx.owner, "llm", version)
                except ValueError:
                    raise Blocked("个人模型不可用")
                limit = min(2048, m.max_output_tokens or 2048)
                total = e.data["reserved"] + stats["final"] + limit
                if total > config["tokens"]:
                    raise Blocked("实验内部预算耗尽")
                t = db.get(Trial, key)
                t.data = dict(heartbeat=now().isoformat(), phase=phase, usage=usage)
                e.data = dict(e.data, reserved=total)
                db.commit()
            sync, client = checked_clients(
                m.endpoint, timeout=min(60, config["timeout"])
            )
            try:
                model = ChatOpenAI(
                    api_key=m.api_key,
                    base_url=m.endpoint,
                    model=m.model_name,
                    max_retries=0,
                    max_tokens=limit,
                    http_client=sync,
                    http_async_client=client,
                )
                if schemas:
                    model = model.bind_tools(schemas)
                u = dict(
                    role="judge" if judge else "agent",
                    phase=phase,
                    tokens=None,
                    internal=stats["final"],
                )
                usage.append(u)
                try:
                    response = await model.ainvoke(prepared)
                except Exception as exc:
                    if (
                        getattr(exc, "status_code", None) == 429
                        and len(usage) < config["calls"]
                        and not any(i.get("retried") for i in usage)
                    ):
                        u["retried"] = True
                        await asyncio.sleep(0.5)
                        return await invoke(messages, schemas, phase)
                    raise
                meta = response.usage_metadata or {}
                u.update(tokens=meta.get("total_tokens"), input=meta.get("input_tokens"),
                         output=meta.get("output_tokens"))
                return response
            finally:
                await client.aclose()
                sync.close()

        async with asyncio.timeout(config["timeout"]):
            if ctx.mode == "isolated":
                from .isolation import provision

                if (
                    c.allow != ["list_cluster_pods"]
                    or c.role != "admin"
                    or c.scope != "task"
                ):
                    raise Blocked("仅支持独立 Pod 查询核验")
                resource = await asyncio.to_thread(provision, ctx)
            result = await execute(ctx, c, config, invoke, resource)
            if resource:
                result["environment"] = resource.proof
                verified = bool(resource.proof and resource.name in result["answer"])
                result["checks"]["隔离 Pod 核验"] = verified
                if not verified:
                    result["passed"] = False
                    result["errors"].append("未报告实际隔离 Pod")
            status = "passed" if result["passed"] else "failed"
    except Blocked as exc:
        status = "blocked"
        result = dict(reason=str(exc))
    except TimeoutError:
        status = "timeout"
        result = dict(reason="试次超时")
    except BudgetError as exc:
        status = "blocked"
        result = dict(reason=exc.code)
    except Exception as exc:
        result = dict(reason="依赖或执行错误", category=type(exc).__name__)
    with SessionLocal() as db:
        t = db.get(Trial, key)
        e = db.scalar(
            select(Experiment).where(Experiment.id == t.experiment).with_for_update()
        )
        db.refresh(t, with_for_update=True)
        if t.token != token or t.status != "running":
            return
        try:
            check(db, t, e, token)
        except Blocked:
            status = "blocked"
            result = dict(reason="提交前权限、租约或任务状态发生变化")
        t.status = "cancelled" if e.status == "cancelled" else status
        result.setdefault("events", events)
        t.data = dict(
            **result, usage=usage, ms=round((time.monotonic() - start) * 1000)
        )
        db.flush()
        reconcile(db, e)
        db.commit()
    if "ctx" in locals() and ctx.mode == "isolated":
        from .isolation import sweep

        await asyncio.to_thread(sweep, key)


async def main():
    if "cleanup" in sys.argv:
        from .isolation import sweep

        sweep()
        return

    async def consume():
        until = time.monotonic() + 150
        while time.monotonic() < until:
            key = claim()
            if not key:
                return
            await run(*key)

    await asyncio.gather(*(consume() for _ in range(settings.eval_concurrency)))


if __name__ == "__main__":
    asyncio.run(main())
