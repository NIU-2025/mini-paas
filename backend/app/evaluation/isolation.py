import hashlib, time
from pathlib import Path
from datetime import timedelta
from sqlalchemy import select
from app.core.config import settings
from app.db.session import SessionLocal
from .tables import Trial, Resource, Cleanup, Feedback, now, Experiment
from .engine import Blocked

NS = "mini-paas-eval"


def cluster():
    from kubernetes import client, config

    auth = Path("/var/run/secrets/kubernetes.io/serviceaccount")
    if (
        not settings.eval_cni_verified
        or not settings.eval_namespace_uid
        or hashlib.sha256((auth / "ca.crt").read_bytes()).hexdigest()
        != settings.eval_cluster_ca_sha256
    ):
        raise Blocked("身份或网络隔离未验证")
    cfg = client.Configuration()
    config.load_incluster_config(client_configuration=cfg)
    api = client.ApiClient(cfg)
    core = client.CoreV1Api(api)
    identity = client.AuthenticationV1Api(api).create_self_subject_review(
        {"apiVersion": "authentication.k8s.io/v1", "kind": "SelfSubjectReview"},
        _request_timeout=5,
    )
    if (
        identity.status.user_info.username
        != "system:serviceaccount:niu-service:agent-eval-worker"
    ):
        raise Blocked("身份不符")
    if (
        core.read_namespace(NS, _request_timeout=5).metadata.uid
        != settings.eval_namespace_uid
    ):
        raise Blocked("命名空间已变化")
    policy = (
        client.NetworkingV1Api(api)
        .list_namespaced_network_policy(NS, _request_timeout=5)
        .items
    )
    if (
        len(policy) != 1
        or policy[0].metadata.name != "deny-all"
        or policy[0].spec.egress
        or policy[0].spec.ingress
        or set(policy[0].spec.policy_types) != {"Ingress", "Egress"}
        or policy[0].spec.pod_selector.match_labels
        or policy[0].spec.pod_selector.match_expressions
    ):
        raise Blocked("隔离策略不符")
    limits = core.read_namespaced_resource_quota(
        "eval-cap", NS, _request_timeout=5
    ).spec.hard
    if (
        not 1 <= int(limits.get("pods", "0")) <= 3
        or limits.get("persistentvolumeclaims") != "0"
        or limits.get("count/jobs.batch") != "0"
    ):
        raise Blocked("评测配额未限制")

    core.read_namespaced_limit_range("eval-limit", NS, _request_timeout=5)
    return core


def verify(p, r):
    if (
        not r.data.get("uid")
        or p.metadata.uid != r.data["uid"]
        or p.metadata.namespace != NS
        or r.data["ns"] != settings.eval_namespace_uid
        or p.metadata.owner_references
        or any(
            (p.metadata.labels or {}).get(k) != v for k, v in r.data["labels"].items()
        )
    ):
        raise Blocked("资源归属不符")


def provision(ctx):
    core = cluster()
    name = "trial-" + ctx.trial
    labels = dict(trial=ctx.trial, experiment=ctx.experiment, owner=str(ctx.owner))
    body = dict(
        apiVersion="v1",
        kind="Pod",
        metadata=dict(name=name, labels=labels),
        spec=dict(
            restartPolicy="Never",
            activeDeadlineSeconds=240,
            automountServiceAccountToken=False,
            securityContext=dict(
                runAsNonRoot=True,
                runAsUser=65532,
                seccompProfile=dict(type="RuntimeDefault"),
            ),
            containers=[
                dict(
                    name="probe",
                    image="registry.k8s.io/pause:3.10",
                    securityContext=dict(
                        allowPrivilegeEscalation=False,
                        capabilities=dict(drop=["ALL"]),
                        readOnlyRootFilesystem=True,
                    ),
                    resources=dict(
                        requests=dict(cpu="10m", memory="8Mi"),
                        limits=dict(cpu="50m", memory="32Mi"),
                    ),
                )
            ],
        ),
    )
    with SessionLocal() as db:
        e = db.scalar(
            select(Experiment).where(Experiment.id == ctx.experiment).with_for_update()
        )
        if e.status != "running" or db.get(Trial, ctx.trial).status != "running":
            raise Blocked("已取消")
        r = Resource(
            owner=ctx.owner,
            trial=ctx.trial,
            status="creating",
            data=dict(labels=labels, ns=settings.eval_namespace_uid),
        )
        db.add(r)
        db.commit()
        pod = core.create_namespaced_pod(NS, body, _request_timeout=8)
        r.data = dict(r.data, uid=pod.metadata.uid)
        r.status = "active"
        db.commit()
        db.refresh(r)

        def read(limit):
            from app.services.monitoring_service import pod_report

            p = core.read_namespaced_pod(name, NS, _request_timeout=5)
            verify(p, r)
            if p.status.phase != "Running":
                raise Blocked("隔离 Pod 未运行")
            read.proof = dict(name=name, uid=p.metadata.uid, phase=p.status.phase)
            report = pod_report([p], False)
            report["data"]["items"][0].pop("node_name", None)
            report["collected_at"] = str(report["collected_at"])
            return report

        read.name = name
        read.proof = None
        for _ in range(12):
            if (
                core.read_namespaced_pod(name, NS, _request_timeout=5).status.phase
                == "Running"
            ):
                return read
            time.sleep(1)
        raise Blocked("隔离 Pod 未就绪")


def sweep(key=None):
    from kubernetes.client.exceptions import ApiException

    with SessionLocal() as db:
        if not key:
            db.query(Feedback).filter(
                Feedback.created < now() - timedelta(days=settings.eval_feedback_days)
            ).delete()
            for t in db.scalars(
                select(Trial)
                .join(Experiment, Trial.experiment == Experiment.id)
                .where(
                    Experiment.status == "cancelled",
                    Trial.status == "running",
                    Trial.lease < now(),
                )
                .limit(50)
            ):
                t.status = "cancelled"
            db.commit()
        q = (
            select(Resource)
            .join(Trial, Trial.id == Resource.trial)
            .where(
                Trial.status.notin_(["queued", "running"]),
                Resource.status.in_(["creating", "active", "retry", "deleting"]),
            )
        )
        if key:
            q = q.where(Resource.trial == key)
        for r in db.scalars(
            q.order_by(Resource.created).limit(8).with_for_update(skip_locked=True)
        ):
            try:
                trial = db.get(Trial, r.trial)
                if (
                    r.owner != trial.owner
                    or r.data["labels"]
                    != dict(
                        owner=str(trial.owner),
                        experiment=trial.experiment,
                        trial=trial.id,
                    )
                    or r.data["ns"] != settings.eval_namespace_uid
                ):
                    raise Blocked("不可确认资源归属")
                core = cluster()
                name = "trial-" + r.trial
                try:
                    p = core.read_namespaced_pod(name, NS, _request_timeout=5)
                except ApiException as exc:
                    if exc.status != 404 or not r.data.get("uid"):
                        raise
                    r.status = "clean"
                else:
                    verify(p, r)
                    core.delete_namespaced_pod(
                        name,
                        NS,
                        body={"preconditions": {"uid": r.data["uid"]}},
                        _request_timeout=5,
                    )
                    r.status = "deleting"
                reason = r.status
            except Exception as exc:
                r.status = "failed"
                reason = type(exc).__name__
            db.add(Cleanup(owner=r.owner, resource=r.id, data=dict(reason=reason)))
        db.commit()
