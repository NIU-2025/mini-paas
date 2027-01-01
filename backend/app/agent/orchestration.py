import json
import re
from .resource_answer import CONFIG, LIVE, METRIC, normalize, render as render_fields
from uuid import uuid4

from app.core.config import settings
from .prompts.intent_router import prediction, RouteIntent, Target
from .prompts.manager import ordered_domains
from .tools.knowledge import question_kind, search_arguments
from .tools.selection import CHANGE, platform_question

LIST = "list_platform_controllers"
DETAIL = "get_platform_controller_detail"
KINDS = ("Deployment", "StatefulSet", "CronJob", "Job")
FIELDS = {
    **dict.fromkeys((*CONFIG, *LIVE), r"(?!)"),
    "runtime_image": r"imageid|实际运行|运行中.{0,10}镜像|实际.{0,6}(?:digest|镜像)|pod.{0,8}当前运行",
    "container_image": "镜像|版本|image|digest",
    "resources": "cpu|内存|limit|request|资源配置",
    "suspend": "暂停|挂起",
    "replicas": "副本",
    "schedule": "调度|定时|几点",
    "logs": "日志",
    "events": "事件",
    "usage": "用量|使用率|占用",
    "status": "状态|健康|异常",
    "quota": "配额",
    "capacity": "容量",
}
HISTORY = r"上周|上个?月|周报|月报|历史报告"
FOLLOW = r"它们?|这些|上述|刚才|下一页|剩下|那几个|继续|那两个|呢[？?]?$"
RESOURCE = r"控制器|deployment|statefulset|cronjob|前后端|后端|前端|backend|frontend|qdrant|mysql|postgresql"
INDEX = r"知识库.{0,10}(索引|入库|同步).{0,6}(任务|进度|状态)"
ADVICE = (
    r"如何|怎么(?!样)|什么是|教程|原理|区别|不要执行|只问|仅解释|不执行|是否可以|能否"
)
BUSINESS = r"配额|集群|节点|实例|pod|pvc?|模型配置|模型服务|任务失败|失败任务|工作空间|命名空间|用户数|后台任务"
SAFE = re.compile(r"[a-z0-9][a-z0-9.-]{0,252}")


def call(tool_name, **args):
    return dict(name=tool_name, args=args, id="call_" + uuid4().hex)


def identifier(row):
    return {k: row[k] for k in ("kind", "namespace", "name", "uid") if row.get(k)}


def valid(row):
    return (
        isinstance(row, dict)
        and row.get("kind") in KINDS
        and all(SAFE.fullmatch(str(row.get(k, ""))) for k in ("namespace", "name"))
        and re.fullmatch("[a-zA-Z0-9-]{0,128}", str(row.get("uid", "")))
    )


class Plan:
    def __init__(self, question, roles, health, diagnosis=False):
        self.original = question
        self.q = q = question.lower()
        self.roles = sorted(roles)
        self.health = health
        self.diagnosis = diagnosis
        previous = health.get("previous") or {}
        self.previous = previous if previous.get("roles") == self.roles else {}
        self.fields = [
            name for name, pattern in FIELDS.items() if re.search(pattern, q)
        ]
        self.names = []
        self.explicit_targets = False
        for alias, name in [
            ("前后端|后端", "backend"),
            ("前后端|前端", "frontend"),
            ("qdrant", "knowledge-qdrant"),
        ]:
            if re.search(alias, q):
                self.names.append(name)
        for item in settings.workload_controller_allowlist.split(","):
            name = item.partition(":")[2].strip()
            if name and name in q and name not in self.names:
                self.names.append(name)
        self.names = self.names[:10]
        self.explicit_targets = bool(self.names)
        self.kind_filter = next(
            (
                k
                for k in KINDS
                if re.search(r"(?<![a-z])" + k.lower() + r"(?![a-z])", q)
            ),
            None,
        )
        self.instance_ids = []
        self.continuation = None
        self.follow = bool(re.search(FOLLOW, q))
        self.namespace = (
            match[1]
            if (
                match := re.search(
                    r"(?:命名空间|namespace)\s*[:=：]?\s*([a-z0-9-]{1,63})", q
                )
            )
            else ""
        )
        self.next_page = bool(re.search("下一页|剩下|继续列", q))
        self.prior = [r for r in self.previous.get("targets", [])[:100] if valid(r)]
        self.inherited = False
        if (
            self.follow
            and self.prior
            and not re.search(BUSINESS.replace("pod|", ""), q)
        ):
            if not self.names and not self.next_page:
                self.names = list(dict.fromkeys(r["name"] for r in self.prior))[:10]
            self.inherited = True
            if self.next_page:
                self.kind_filter = self.previous.get("kind")
                self.namespace = self.previous.get("namespace", "")
                self.names = self.previous.get("names", [])[:10]
        if (
            self.previous.get("domain") == "instance"
            and self.follow
            and not re.search(RESOURCE + "|集群|任务|节点|存储|模型|pod", q)
        ):
            self.instance_ids = [
                i for i in self.previous.get("ids", [])[:10] if type(i) is int and i > 0
            ]
            self.inherited = bool(self.instance_ids)
        self.page = int(m[1]) if (m := re.search(r"第\s*(\d{1,5})\s*页", q)) else None
        self.quantity = (
            int(m[1])
            if (m := re.search(r"(?:前|只看|只要|列出|显示)\s*(\d{1,5})\s*[个条件]", q))
            else None
        )
        if (
            self.next_page
            and not re.search(RESOURCE + "|" + BUSINESS, q)
            and self.previous.get("page_tool")
            in (
                "list_storage_resources",
                "list_knowledge_index_jobs",
                "list_abnormal_workloads",
            )
        ):
            self.continuation = self.previous["page_tool"]
            self.inherited = True
        self.history = bool(re.search(HISTORY, q))
        self.index = bool(re.search(INDEX, q))
        self.advice = bool(re.search(ADVICE, q)) and not re.search(
            "再帮我|现在就|请帮我执行", q
        )
        self.hint = question_kind(question)
        if (
            not self.hint
            and self.advice
            and re.search(r"cpu|limits?|requests?|内存", q)
        ):
            self.hint = "technical"
        self.explicit = bool(
            re.search("目前|现在|当前|实际|我的|查询|查看|实时|现状", q)
        )
        self.controller = bool(
            self.names
            or (self.inherited and not self.continuation and not self.instance_ids)
            or self.kind_filter
            or "控制器" in q
        )
        self.doc = (
            self.hint == "document"
            and not self.index
            and not re.search("知识库.{0,6}(不可用|未配置|故障)", q)
        )
        self.live_hint = bool(
            self.index
            or self.inherited
            or (
                (self.controller or re.search(BUSINESS, q))
                and (
                    self.explicit
                    or (not self.advice and not self.doc and not self.history)
                )
            )
        )
        self.fast = (self.doc or self.hint == "technical") and not (
            diagnosis or self.live_hint or self.history or self.follow
        )
        self.rows, self.details, self.results = {}, {}, []
        self.failures, self.seen, self.attempted = {}, set(), set()
        self.pages = self.supplements = 0
        self.paging = {}
        self.entities = []
        self.next_reads = []
        self.total = self.collected = None
        self.stop = ""
        self.partial = bool(
            self.inherited
            and len(self.prior) > 10
            and not self.next_page
            and len(self.names) == 10
        )
        self.outstanding = []
        self.verified_instances = []
        self.deferred_knowledge = []
        self.model_first = False
        self.required = []
        self.priority = []
        self.coverage_map = {}
        self.denominator = "requests" if re.search("申请|请求|request", q) else "limits"
        self.precise = bool(
            self.names
            and not (
                self.follow or self.history or self.doc or self.advice or self.diagnosis
            )
            and re.search("资源|用量|使用率|占用|cpu|内存|镜像|副本|消耗", q)
            and not re.search(
                "并|解释|为什么|同时|建议|对比|分析|日志|趋势|故障|异常|如何|创建|构建|启动|停止|重启|执行|操作|审批|或者|还是|失败|诊断",
                q,
            )
            and not CHANGE.search(q)
        )
        self.fast |= self.precise
        self.fetched = set()
        self.direct = []
        self.controlled = False
        self.clarify = False

    def resolve(self, domains, available):
        suggestion, self.source, self.reason = prediction.get()
        p = suggestion or RouteIntent(domains=[], ambiguous=False)
        q = self.q
        if self.diagnosis:
            self.source = "server"
        if not self.names and not self.diagnosis:
            for t in p.targets:
                if (
                    len(self.names) < 10
                    and not t.name.startswith(("sk-", "pk-"))
                    and t.name not in self.names
                    and t.type.lower()
                    in (
                        "controller",
                        "控制器",
                        "deployment",
                        "statefulset",
                        "cronjob",
                        "job",
                    )
                    and SAFE.fullmatch(t.name)
                    and t.name in q
                ):
                    self.names.append(t.name)
                    self.controller = True
        if (
            not self.fields
            and self.controller
            and not re.search("哪些|列表|列出|下一页|剩下", q)
        ):
            self.fields = list(
                dict.fromkeys(f for f in p.requested_fields if f in FIELDS)
            )
        if self.names and not self.fields and self.inherited and not self.next_page:
            self.fields = [f for f in self.previous.get("fields", []) if f in FIELDS]
        if self.controller:
            self.fields = normalize(q, self.fields)
            if self.inherited and not self.fields and not self.next_page:
                self.fields = normalize(
                    q, [f for f in self.previous.get("fields", []) if f in FIELDS]
                )
        change = CHANGE.search(q) or re.search(
            "重启|启动|停止|创建|构建|制作|生成.{0,20}镜像", q
        )
        explicit_action = re.search(
            r"重启|启动|停止|创建|构建|制作|生成.{0,20}镜像|删除|暂停|恢复|扩容|缩容|切换|升级|调整|更新|设置|改成|改为|改到|换成|调至|设为|扩到|缩到|删掉|停用|启用|重设|scale",
            q,
        )
        self.write = bool(
            change
            and explicit_action
            and not (
                self.advice
                or self.diagnosis
                or self.doc
                or re.search(
                    "不要|别帮|禁止|不想|取消|是否|有没有|历史|怎么|变更记录|更新情况|上次|谁改|刚才|是否成功|进度|构建状态|构建日志|构建失败|什么时间|暂停状态|记录|结果|为什么",
                    q,
                )
            )
        )
        self.live = bool(
            self.diagnosis
            or self.live_hint
            or self.write
            or (
                not self.fast
                and not self.history
                and (
                    self.hint == "live"
                    or p.requires_live_data
                    or p.intent in ("platform_read", "diagnosis", "mixed")
                    or "readonly" in p.domains
                    or "monitoring" in p.domains
                )
            )
        )
        self.mixed = bool(
            self.live
            and not (self.write or self.diagnosis)
            and (
                self.doc
                or self.history
                or re.search(
                    r"并解释|并说明|再解释|以及原理|并介绍|顺便解释|同时解释", q
                )
                or (
                    p.intent == "mixed"
                    and p.requires_knowledge
                    and re.search("解释|原理|建议|对比|文档", q)
                )
            )
        )
        self.rag = not self.diagnosis and (
            self.doc
            or (
                not self.live
                and not self.history
                and (
                    self.fast
                    or p.intent in ("document_qa", "technical_qa")
                    or p.requires_knowledge
                )
            )
        )
        self.kind = (
            "document"
            if self.doc or p.intent == "document_qa"
            else "technical"
            if self.rag
            else "live"
            if self.live
            else None
        )
        self.clarify = bool(
            self.follow
            and not self.names
            and not self.inherited
            and re.search("它们?|这些|下一页|剩下", q)
            and not self.write
            and not re.search(BUSINESS, q)
        )
        selected = set(domains)
        if not self.write:
            selected.discard("instance_write")
            if not re.search("构建", q) or self.advice:
                selected.discard("image_build")
        if self.rag or self.history:
            selected.add("knowledge")
        elif self.live:
            selected.discard("knowledge")
        if (
            self.live
            and not self.write
            and not self.diagnosis
            and not self.history
            and not self.controller
            and not selected.intersection(
                {"readonly", "monitoring", "platform_maintenance"}
            )
        ):
            selected.add("readonly")
        if self.live and (platform_question(q) or self.controller or self.index):
            selected.add("platform_maintenance")
        if self.rag and not self.live:
            selected = {"knowledge"}
        self.domains = (
            () if self.diagnosis else ordered_domains(selected & set(available))
        )
        self.controlled = bool(
            self.controller
            and self.live
            and not (self.write or self.diagnosis or self.index)
            and not re.search("异常|失败|故障|诊断|日志|事件|趋势|操作记录|构建", q)
        )
        if (
            self.controlled
            and self.names
            and not self.fields
            and not re.search("哪些|列表|列出|下一页|剩下", q)
        ):
            self.fields = ["status"]
        self.intent = (
            "diagnosis"
            if self.diagnosis
            else "platform_write"
            if self.write
            else "mixed"
            if self.mixed
            else "historical_query"
            if self.history
            else "diagnosis"
            if self.live and re.search("故障|异常|诊断", q)
            else "platform_read"
            if self.live
            else self.kind + "_qa"
            if self.rag
            else "conversation"
            if p.intent == "conversation" or "你好" in q
            else "unknown"
        )
        self.coverage = (
            "list_page"
            if self.page or self.quantity or self.next_page
            else "specific_targets"
            if len(self.names) > 1
            else "single"
            if self.names
            else "list_all"
            if self.controlled or re.search("所有|哪些|全部", q)
            else p.coverage
        )
        self.route = RouteIntent(
            intent=self.intent,
            domains=list(self.domains),
            ambiguous=self.clarify,
            targets=[
                Target(type=self.kind_filter or "controller", name=n)
                for n in self.names
            ],
            requested_fields=self.fields,
            requires_live_data=self.live,
            requires_write=self.write,
            requires_knowledge=self.rag or self.history,
            coverage=self.coverage,
            clarification_reason="需要确认目标" if self.clarify else "",
        )
        self.readers = []
        if set(self.fields).intersection(LIVE):
            self.readers.append(METRIC)
        if set(self.fields).difference(LIVE) or not self.fields:
            self.readers.append(DETAIL)
        self.prepare()
        self.model_first = self.required == ["get_cluster_overview"] and not self.mixed
        return self.domains

    def prepare(self):
        if self.diagnosis or self.write or self.clarify:
            return
        q = self.q
        self.limit = min(
            settings.agent_max_list_items,
            50,
            self.quantity or (self.previous.get("limit", 20) if self.next_page else 20),
        )
        self.start = self.page or (
            self.previous.get("page", 0) + 1 if self.next_page else 1
        )
        if self.controlled:
            self.priority = [LIST, *self.readers]
            known = [
                r
                for r in self.prior
                if r["name"] in self.names
                and (not self.namespace or r["namespace"] == self.namespace)
                and (not self.kind_filter or r["kind"] == self.kind_filter)
            ]
            if (
                self.fields
                and self.names
                and self.inherited
                and all(sum(r["name"] == n for r in known) == 1 for n in self.names)
            ):
                self.priority = [*self.readers, LIST]
                self.direct.extend(
                    self.read_call(t, r) for r in known for t in self.readers
                )
            else:
                self.direct.append(self.list_call(self.start))
        elif self.instance_ids:
            if "quota" in self.fields:
                self.direct.append(call("get_my_resource_quota"))
            else:
                tool = (
                    "get_instance_logs"
                    if "logs" in self.fields
                    else "get_instance_detail"
                )
                self.direct.extend(call(tool, instance_id=i) for i in self.instance_ids)
        elif self.continuation:
            args = dict(page=self.start, limit=self.limit)
            if self.continuation == "list_storage_resources":
                args["kind"] = self.previous.get("storage_kind")
            self.direct.append(call(self.continuation, **args))
        elif self.live:
            for pattern, name in [
                (INDEX, "list_knowledge_index_jobs"),
                ("异常.*pod|pod.*异常|crashloop|pending", "list_abnormal_workloads"),
                ("我的实例|实例列表|有哪些实例", "list_my_instances"),
                ("配额", "get_my_resource_quota"),
                ("节点|node|集群", "get_cluster_overview"),
                ("模型配置|模型服务|重排序状态", "get_model_service_status"),
                ("失败任务|任务失败|失败的任务", "list_recent_failed_tasks"),
                ("工作空间", "get_my_workspace"),
                ("prometheus|采集目标", "get_prometheus_targets_health"),
            ]:
                if re.search(pattern, q) and not (
                    name == "get_my_resource_quota" and re.search("用户|他人", q)
                ):
                    self.direct.append(call(name))
            for kind in ["pv", "pvc"]:
                if re.search(kind + "(?![a-z])", q):
                    self.direct.append(call("list_storage_resources", kind=kind))
            if "节点" in q or "node" in q:
                self.priority.extend(
                    ["get_node_metrics_history" if "趋势" in q else "get_node_detail"]
                )
        for c in self.direct:
            if c["name"] in (
                "list_storage_resources",
                "list_knowledge_index_jobs",
                "list_abnormal_workloads",
            ):
                c["args"].update(page=self.start, limit=self.limit)
        if self.history:
            month = "月" in q
            if not month or "admin" in self.roles:
                self.direct.append(
                    call(
                        "get_report_metrics",
                        period="last_month" if month else "last_week",
                        report_type="platform_monthly_report"
                        if month
                        else "platform_weekly_report"
                        if "admin" in self.roles and "我的" not in q
                        else "user_weekly_report",
                    )
                )
            else:
                self.stop = "无权查询平台月报"
        if self.mixed and self.rag:
            self.direct.append(
                call("search_knowledge", **search_arguments(self.original))
            )
        self.required = list(dict.fromkeys(c["name"] for c in self.direct))
        self.priority = list(dict.fromkeys(self.priority + self.required))

    def read_call(self, tool, row):
        args = identifier(row)
        if tool == METRIC:
            args["denominator"] = self.denominator
        elif tool == DETAIL:
            args["include_pods"] = "runtime_image" in self.fields
        return call(tool, **args)

    def list_call(self, page):
        args = dict(page=page, limit=self.limit)
        if self.namespace:
            args["namespace"] = self.namespace
        if self.kind_filter:
            args["kind"] = self.kind_filter
        if self.names:
            args["names"] = self.names
        if len(self.names) == 1:
            args["keyword"] = self.names[0]
        return call(LIST, **args)

    def candidates(self, tools):
        if self.diagnosis:
            return tools
        if self.rag and not self.live:
            return [t for t in tools if t.name == "search_knowledge"]
        tools = [
            t
            for t in tools
            if (self.write or t.risk_level == "readonly")
            and (
                t.name != "search_knowledge"
                or self.rag
                or self.history
                or (self.source == "fallback" and not self.live)
            )
            and (t.name != "get_report_metrics" or self.history)
        ]
        if self.controlled and not self.mixed:
            return [t for t in tools if t.name in (LIST, *self.readers)]
        if (self.source == "fallback" and not self.write) or self.intent == "unknown":
            tools = [t for t in tools if t.risk_level == "readonly"]
        targets = {t.type.lower() for t in self.route.targets}
        matching = []
        for t in tools:
            capability = t.capability
            if t.risk_level != "readonly":
                continue
            if (
                capability.domain in self.q
                or capability.target in targets
                or capability.target in self.q
            ):
                if set(capability.fields).intersection(self.fields) or (
                    capability.paged and self.coverage.startswith("list")
                ):
                    matching.append(t.name)
        self.priority = list(dict.fromkeys(self.priority + matching))
        return tools

    def consume(self, calls, results):
        for c, result in zip(calls, results):
            self.outstanding = [
                item for item in self.outstanding if item["name"] != c["name"]
            ]
            name, args = c["name"], c["args"]
            if name in (METRIC, DETAIL):
                self.fetched.add(
                    (name, args.get("namespace"), args.get("kind"), args.get("name"))
                )
            ok = result.get("ok")
            code = (result.get("error") or {}).get("code", "查询失败")
            data = result.get("data") if ok else {}
            if not ok:
                self.failures[
                    args.get("name")
                    if name in (DETAIL, METRIC) and args.get("name")
                    else name
                ] = {
                    "FORBIDDEN": "没有权限",
                    "TOOL_TIMEOUT": "查询超时",
                    "NOT_FOUND": "对象不存在",
                    "MODEL_CONFIG": "未配置重排序服务",
                    "INVALID_ARGUMENTS": "参数无效",
                    "LIMIT": "预算不足",
                }.get(code, "查询失败")
                continue
            if name == "list_my_instances" and isinstance(data,dict) and "items" in data:
                self.partial |= bool(data.get("has_more") or data.get("page",1)>1)
                data = data["items"]
            if not isinstance(data, dict):
                if name == "list_my_instances" and isinstance(data, list):
                    self.partial |= len(data)>10 and "状态" in self.q
                    self.instances = data[:10]
                    self.verified_instances = [
                        r["id"]
                        for r in self.instances
                        if isinstance(r, dict) and type(r.get("id")) is int
                    ]
                continue
            if (
                name in ("get_instance_detail", "get_instance_logs")
                and type(args.get("instance_id")) is int
            ):
                self.verified_instances.append(args["instance_id"])
            if name not in (METRIC, DETAIL) or (
                name == DETAIL and "runtime_image" in self.fields
            ):
                self.partial |= bool(data.get("partial") or data.get("truncated"))
            if name in self.pool and self.pool[name].capability.paged and name != LIST:
                page, limit = args.get("page", 1), args.get("limit", 20)
                items, total = data.get("items") or [], data.get("total")
                self.pages += 1
                if isinstance(total, int):
                    self.total = total
                self.paging = dict(
                    roles=self.roles,
                    page_tool=name,
                    page=page,
                    limit=limit,
                    domain=self.pool[name].capability.domain,
                    storage_kind=args.get("kind"),
                    collected_at=str(data.get("collected_at") or "")[:32],
                )
                for item in items:
                    if (
                        isinstance(item, dict)
                        and len(self.entities) < settings.agent_max_list_items
                    ):
                        entity = {
                            k: item[k]
                            for k in ("id", "uid", "name", "namespace")
                            if k in item
                            and re.fullmatch("[A-Za-z0-9.-]{1,128}", str(item[k]))
                        }
                        if entity and entity not in self.entities:
                            self.entities.append(entity)
                if (
                    isinstance(total, int)
                    and total > page * limit
                    and items
                    and not self.next_page
                    and not self.page
                    and (
                        self.coverage == "list_all"
                        or self.quantity
                        and self.quantity > page * limit
                    )
                ):
                    if (
                        self.pages < settings.agent_max_list_pages
                        and (page + 1) * limit <= settings.agent_max_list_items
                    ):
                        self.next_reads.append(call(name, **{**args, "page": page + 1}))
                    else:
                        self.stop = "达到分页上限，可说“下一页”继续"
            if name == LIST:
                self.pages += 1
                self.total = data.get("total")
                self.collected = str(data.get("collected_at") or "")[:32]
                self.last_page = args.get("page", 1)
                self.last_size = len(data.get("items") or [])
                for row in data.get("items") or []:
                    if valid(row) and (not self.names or row["name"] in self.names):
                        if len(self.rows) < settings.agent_max_list_items:
                            self.rows[
                                row.get("uid")
                                or (row["kind"], row["namespace"], row["name"])
                            ] = {
                                k: row.get(k)
                                for k in (
                                    "kind",
                                    "namespace",
                                    "name",
                                    "uid",
                                    "progress",
                                    "ready",
                                    "desired",
                                    "suspend",
                                    "schedule",
                                    "terminal",
                                    "succeeded",
                                    "failed",
                                )
                            }
            elif name in (METRIC, DETAIL) and valid(data):
                if any(
                    data.get(k) != args[k]
                    for k in ("namespace", "name", "kind", "uid")
                    if args.get(k)
                ):
                    self.failures[args["name"]] = "对象已变化"
                    continue
                key = (data["namespace"], data["kind"], data["name"])
                target = self.details.setdefault(key, identifier(data))
                if target.get("uid") and target["uid"] != data.get("uid"):
                    self.failures[data["name"]] = "对象已变化"
                    continue
                if name == METRIC:
                    target["metrics"] = data
                else:
                    target.update(data)
            elif name == "list_abnormal_workloads":
                self.abnormal = (getattr(self, "abnormal", None) or []) + (
                    data.get("items") or []
                )
            if name not in (LIST, DETAIL, "search_knowledge", "get_report_metrics"):
                self.results.append(name)

    def more(self):
        if self.next_reads:
            calls, self.next_reads = self.next_reads, []
            return calls
        if self.controlled:
            if (
                self.pages
                and LIST not in self.failures
                and not self.page
                and not self.next_page
            ):
                more = (
                    self.last_page * self.limit < self.total
                    if isinstance(self.total, int)
                    else self.last_size >= self.limit
                )
                enough = self.quantity and len(self.rows) >= self.quantity
                if more and not enough and self.last_size:
                    if (
                        self.pages < settings.agent_max_list_pages
                        and len(self.rows) < settings.agent_max_list_items
                    ):
                        return [self.list_call(self.last_page + 1)]
                    self.stop = "达到分页或条目上限，可说“下一页”继续"
            if self.fields:
                calls = []
                for row in list(self.rows.values())[: self.quantity]:
                    if (
                        self.names
                        and sum(r["name"] == row["name"] for r in self.rows.values())
                        > 1
                    ):
                        self.failures[row["name"]] = (
                            "存在多个同名对象，请指定命名空间和类型"
                        )
                        continue
                    key = (row["namespace"], row["kind"], row["name"])
                    for tool in self.readers:
                        if (tool, *key) not in self.fetched and row[
                            "name"
                        ] not in self.failures:
                            calls.append(self.read_call(tool, row))
                return calls
        if getattr(self, "abnormal", None) and re.search(
            "原因|为什么|诊断|排查|日志|事件", self.q
        ):
            rows, self.abnormal = self.abnormal[:3], None
            return [
                call(
                    "diagnose_platform_workload",
                    kind="Pod",
                    namespace=r["namespace"],
                    name=r["name"],
                    uid=r["uid"],
                    include_logs=True,
                )
                for r in rows
                if r.get("namespace") and r.get("name") and r.get("uid")
            ]
        if getattr(self, "instances", None) and "状态" in self.q:
            rows, self.instances = self.instances, None
            return [
                call("get_instance_detail", instance_id=r["id"])
                for r in rows
                if r.get("id")
            ]
        return []

    def remember(self):
        targets = [identifier(r) for r in self.rows.values()] or [
            identifier(d) for d in self.details.values()
        ]
        if self.verified_instances:
            self.health["business_context"] = dict(
                roles=self.roles,
                domain="instance",
                fields=self.fields,
                ids=list(dict.fromkeys(self.verified_instances))[:10],
                intent=self.intent,
            )
        if self.paging:
            self.health["business_context"] = dict(
                **self.paging,
                entities=self.entities[:100],
                fields=self.fields,
                intent=self.intent,
            )
        if targets:
            self.health["business_context"] = dict(
                roles=self.roles,
                targets=targets[:100],
                fields=self.fields,
                page=getattr(self, "last_page", 1),
                kind=self.kind_filter,
                limit=getattr(self, "limit", 20),
                collected_at=self.collected,
                namespace=self.namespace,
                names=self.names,
                domain="controller",
                intent=self.intent,
            )

    def render(self):
        if self.clarify:
            return "请指定要查询的对象名称或列表范围。"
        if not self.controlled:
            return ""
        lines = render_fields(self)
        done = (
            {k[2] for k in self.details}
            if self.fields
            else {r["name"] for r in self.rows.values()}
        )
        for n in self.names:
            if n not in done and n not in self.failures:
                self.failures[n] = (
                    "未覆盖"
                    if self.stop or self.partial or not self.pages
                    else "授权列表中未找到"
                )
        labels = {
            LIST: "控制器列表",
            DETAIL: "控制器详情",
            "search_knowledge": "文档检索",
            "get_report_metrics": "历史报告",
        }
        lines.extend(f"{labels.get(k, k)}：{v}" for k, v in self.failures.items())
        if (
            self.partial
            and len(self.prior) > 10
            and not self.explicit_targets
            and self.inherited
            and not self.next_page
        ):
            lines.append(
                f"上轮共 {len(self.prior)} 个目标，本轮仅选取前 {len(self.names)} 个，请按名称指定其余目标。"
            )
        if self.fields and self.rows and len(self.details) < len(self.rows):
            lines.append(
                f"详情已取得 {len(self.details)}/{len(self.rows)}，其余未确认。"
            )
        if self.partial:
            lines.append("部分数据未取得，以上仅为已查询结果。")
        if self.stop:
            lines.append(self.stop)
        from app.core.token_budget import count_text, clip_text

        text = "\n\n".join(lines) or "授权范围内未取得匹配数据。"
        budget = settings.internal_budget_tool_results_tokens
        if count_text(text) > budget:
            self.partial = True
            return (
                clip_text(text, budget)
                + "\n\n展示预算不足，部分结果已省略，请缩小范围继续查询。"
            )
        return text

    @property
    def business_status(self):
        if self.clarify:
            return "需澄清"
        values = [s for row in self.coverage_map.values() for s in row.values()]
        if (
            self.controlled
            and (values or self.failures or self.stop)
            and not any(s in ("完整", "部分") for s in values)
            and not (self.rows and not self.fields)
        ):
            return "失败"
        return "部分完成" if self.partial or self.failures or self.stop else "完成"

    def bind(self, candidates, selected, registry, stages, rebind):
        self.pool = {t.name: t for t in candidates if t.risk_level == "readonly"}
        self.selected = selected
        self.registry = registry
        self.stages = stages
        self.rebind = rebind
        self.pending = []
        direct = self.direct
        if self.controlled and self.mixed:
            self.deferred_knowledge = [
                c for c in direct if c["name"] == "search_knowledge"
            ]
            direct = [c for c in direct if c["name"] != "search_knowledge"]
        return self.schedule(direct, settings.agent_max_tool_calls)

    def exclusion(self, name):
        tool = self.registry.get(name)
        if not tool:
            return "未注册或未配置"
        if not tool.enabled:
            return "未启用"
        if not tool.allowed_roles.intersection(self.roles):
            return "没有权限"
        return "本轮不可用" if name not in self.pool else "工具预算不足"

    def schedule(self, calls, remaining):
        fresh = []
        for c in calls:
            name = c["name"]
            key = (name, json.dumps(c["args"], sort_keys=True, ensure_ascii=False))
            if key in self.seen:
                continue
            self.seen.add(key)
            if name not in self.pool:
                self.failures[name] = self.exclusion(name)
                continue
            fresh.append(c)
        if len(fresh) > remaining:
            self.stop = "达到工具调用或迭代上限"
            fresh = fresh[:remaining]
        missing = list(
            dict.fromkeys(c["name"] for c in fresh if c["name"] not in self.selected)
        )
        ready = [c for c in fresh if c["name"] in self.selected]
        if missing and ready:
            self.pending = [c for c in fresh if c["name"] in missing]
            for c in self.pending:
                self.seen.discard(
                    (
                        c["name"],
                        json.dumps(c["args"], sort_keys=True, ensure_ascii=False),
                    )
                )
        elif missing:
            with self.stages.measure("tool_supplement") as step:
                if (
                    self.supplements < settings.agent_max_tool_supplements
                    and not self.attempted.intersection(missing)
                ):
                    self.attempted.update(missing)
                    self.supplements += 1
                    self.rebind(missing)
                else:
                    self.stop = "达到补选上限或重复补选"
                ready = [c for c in fresh if c["name"] in self.selected]
                for n in missing:
                    if n not in self.selected:
                        self.failures[n] = self.stop or self.exclusion(n)
                step.details = dict(
                    补选=missing,
                    已绑定=sorted(self.selected.intersection(missing)),
                    停止原因=self.stop or "无",
                )
        return ready

    def advance(self, remaining, blocked):
        with self.stages.measure("query_coverage") as step:
            if blocked:
                self.stop = (
                    "没有权限，停止补查"
                    if blocked == "FORBIDDEN"
                    else "参数无效，停止补查"
                )
            pending, self.pending = self.pending + self.outstanding, []
            self.outstanding = []
            for c in pending:
                self.seen.discard(
                    (
                        c["name"],
                        json.dumps(c["args"], sort_keys=True, ensure_ascii=False),
                    )
                )
            calls = [] if blocked else self.schedule(pending + self.more(), remaining)
            if not calls and not blocked and self.deferred_knowledge:
                calls = self.schedule(self.deferred_knowledge, remaining)
                self.deferred_knowledge = []
            self.remember()
            rendered = self.render() if not calls and self.controlled else ""
            answer = "" if self.mixed else rendered
            step.details = dict(
                预期目标=len(self.names) or self.total or 0,
                页数=self.pages,
                覆盖条数=len(self.rows) or len(self.entities),
                已取详情=len(self.details),
                字段覆盖=[
                    f"{k} {f} {v}"
                    for k, states in self.coverage_map.items()
                    for f, v in states.items()
                ][:40],
                失败数=len(self.failures),
                缺失项=[k + " " + v for k, v in list(self.failures.items())[:10]],
                待补查=len(calls),
                停止原因=self.stop or ("继续查询" if calls else "无其他可补查项"),
                结果="查询中" if calls else self.business_status,
            )
            return calls, answer
