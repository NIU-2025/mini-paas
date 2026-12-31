import re
from datetime import datetime, timezone
import sqlalchemy as sa
from app.models import User
from app.models.instance import Instance
from app.models.knowledge import KnowledgeDocument
from app.models.agent import OperationAudit
from app.models.image_build_task import ImageBuildTask
from app.models.agent import AgentRun
from app.models.model_service import PersonalModelVersion

MODULES = dict(
    dependency='依赖服务',
    logs='日志中心',
    agent='AI 助手',
    tool='工具调用',
    approval='操作审批',
    auth='认证与用户',
    instance='实例管理',
    instances='实例管理',
    quota='资源配额',
    build='镜像构建',
    registry='镜像仓库',
    platform='平台运维',
    monitoring='资源监控',
    knowledge='知识库',
    embedding='向量化',
    ingestion='文档入库',
    index='知识索引',
    report='知识报告',
    snapshot='数据快照',
    model='模型服务',
    alerts='告警检测',
    incident='异常管理',
    observability='助手监控',
    terminal='终端',
    system='系统运行',
    http='接口访问',
    namespace='命名空间',
    admin='管理后台',
    ssh='远程连接',
    rag='知识检索',
    catalog='软件目录',
    jobs='后台任务',
)
LABELS = dict(
    unchanged='未发生变化',
    blocked='校验拒绝',
    accepted='已接受请求',
    executed='已执行',
    scanning='扫描中',
    building='构建中',
    pushing='推送中',
    scan_blocked='已阻止登记',
    succeeded='成功',
    failed='失败',
    submitted='已提交',
    running='执行中',
    started='已开始',
    completed='已完成',
    degraded='已降级',
    warning='警告',
    denied='已拒绝',
    unknown='结果未确认',
    recovered='已恢复',
    unavailable='不可用',
    interrupted='已中断',
    timed_out='超时',
    cancelled='已取消',
    partial='部分完成',
    deleted='已删除',
    updated='已更新',
    compensation_failed='补偿失败',
    compensation_verified='补偿已核实',
    firing='告警中',
    awaiting_approval='等待审批',
    provisioning='创建中',
    pending='待处理',
    ready='已就绪',
    active='已启用',
    disabled='已停用',
    approved='已批准',
    starting='启动中',
    stopping='停止中',
    restarting='重启中',
    cleanup_pending='等待清理',
    deleting='删除中',
    idle='操作结束',
    skipped='已跳过',
    queued='排队中',
    expired='已过期',
    rejected='已拒绝',
    not_started='尚未执行',
    executing='执行中',
)
STAGES = dict(
    startup_probe='任务启动依赖检测',
    dense_unavailable='向量召回不可用',
    bm25_unavailable='关键词召回不可用',
    rerank_fallback='重排序回退',
    knowledge_audits='知识库操作',
    embedding_build_versions='向量版本构建',
    request='接口请求',
    authentication='身份认证',
    login='登录',
    users='用户账号变更',
    roles='角色变更',
    instances='实例状态变更',
    user_resource_quotas='用户配额变更',
    instance_resource_allocations='实例资源分配',
    operation_audits='平台操作',
    agent_runs='助手运行',
    agent_tool_executions='工具执行',
    agent_operation_plans='助手操作计划',
    agent_operation_plan_items='计划项',
    trace_query='Langfuse 链路查询',
    persist_result='保存助手回答',
    model_attempt='模型调用',
    model_test='模型连接测试',
    personal_model_versions='个人模型版本',
    personal_model_current='个人模型配置',
    model_call='大模型推理',
    prompt_router='意图识别',
    router_rules='意图规则兜底',
    router_all='意图全域兜底',
    router_validation='意图响应校验',
    router_format_retry='意图格式重试',
    tool_dispatch='工具调用',
    dispatch_result='工具执行结果',
    query_embedding='查询向量化',
    reranker='重排序',
    dense_search='向量召回',
    bm25_search='关键词召回',
    knowledge_documents='知识库文档',
    knowledge_document_versions='文档版本',
    knowledge_indexes='索引状态',
    knowledge_ingestion_jobs='文档入库任务',
    embedding_generations='向量索引迁移',
    knowledge_report_runs='报告任务',
    knowledge_daily_snapshots='每日快照',
    image_build_tasks='镜像构建任务',
    container_images='镜像配置',
    alert_transition='告警状态',
    dependency_observed='依赖检测',
    rule_change='告警规则变更',
    incident_change='异常处理',
    startup='服务启动',
    shutdown='服务关闭',
    mysql_probe='MySQL 检测',
    checkpoint_connect='检查点连接',
    checkpoint_ready='检查点就绪',
    checkpoint_probe='检查点检测',
    pvc_cleanup='存储卷清理',
    cleanup_verified='资源释放核验',
    cleanup_retry='资源清理重试',
    create_resources='创建实例资源',
    disconnect='终端连接结束',
    socket_accepted='终端连接',
    run_exception='助手执行异常',
    unhandled='接口处理异常',
    job_terminal='定时任务执行',
    result_commit='保存运行结果',
    load_context='整理会话信息',
    summary_fallback='摘要生成兜底',
    knowledge_planner_fallback='知识检索规划兜底',
    evidence_fallback='证据筛选兜底',
    recovery='运行恢复',
)
ACTIONS = dict(
    controller_update='更新控制器配置',
    controller_image='更新控制器镜像',
    controller_resources='修改控制器资源',
    deployment_scale='调整副本数',
    cronjob_schedule='修改定时计划',
    cronjob_suspend='调整定时任务启停',
    platform_pod_delete='删除异常 Pod',
    start='启动实例',
    stop='停止实例',
    restart='重启实例',
    delete='删除实例',
    recreate='重建实例',
    create='创建实例',
    starting='启动实例',
    stopping='停止实例',
    restarting='重启实例',
    deleting='删除实例',
    provisioning='创建实例',
    start_instance='启动实例',
    stop_instance='停止实例',
    restart_instance='重启实例',
    delete_instance='删除实例',
    create_instance='创建实例',
    instance_start='启动实例',
    instance_stop='停止实例',
    instance_restart='重启实例',
    instance_delete='删除实例',
    instance_create='创建实例',
    image_build='构建镜像',
    delete_pod='删除 Pod',
)
AUTH = dict(
    AUTH_LOGIN_FAILED='登录凭据验证失败',
    AUTH_TOKEN_MISSING='未携带有效的 Bearer 凭据',
    AUTH_TOKEN_EXPIRED='登录凭据已过期',
    AUTH_TOKEN_INVALID='凭据校验失败',
    AUTH_USER_NOT_FOUND='认证账号不存在',
    AUTH_USER_DISABLED='账号不可用',
    AUTH_PERMISSION_DENIED='当前账号权限不足',
    AUTH_TOKEN_REVOKED='登录版本已失效',
    AUTH_USER_UNVERIFIED='账号未完成验证',
)
FIELDS = 'critical high action previous current actor_kind source owner model_name model_kind version tool stage cpu_millicores memory_mib storage_gib image_ref document_id chunk_count phase approval_status request actual controller kind container node reason rule_id processed succeeded failed namespace job_name pod_name attempt role_code enabled'.split()


def clean(v):
    if isinstance(v, (int, bool)):
        return v
    if (
        not isinstance(v, str)
        or not v.strip()
        or re.search(
            r'(?i)bearer|sk-|eyJ[\w-]+\.|password|token|secret|api.?key|cookie|://|[\r\n<>]|[\w-]{48}', v
        )
    ):
        return None
    return v.strip()[:255]


def snapshot(source):
    out = {k: clean(source.get(k)) for k in FIELDS if clean(source.get(k)) is not None}
    changes = source.get('changes')
    if isinstance(changes, list):
        out['changes'] = [
            {k: clean(c.get(k)) for k in ('label', 'before', 'after', 'container')}
            for c in changes[:20]
            if isinstance(c, dict)
            and re.fullmatch(
                r'(image|replicas|(?:requests|limits)\.(?:memory|cpu)|cpu|memory|suspend|schedule)',
                str(c.get('label')),
            )
        ]
    return out


def controller_changes(old, new):
    # Only inspect controller spec fields with non-secret scalar values.
    def fields(document):
        spec = document.get('spec') or {}
        for key in ('replicas', 'suspend', 'schedule'):
            if key in spec:
                yield ('', key), spec[key]
        if 'jobTemplate' in spec:
            spec = (spec['jobTemplate'] or {}).get('spec', {})
        pod = (spec.get('template') or {}).get('spec') or {}
        for group in ('containers', 'initContainers'):
            for item in pod.get(group) or []:
                name = item.get('name')
                yield (name, 'image'), item.get('image')
                for section in ('limits', 'requests'):
                    for key in ('cpu', 'memory'):
                        yield (
                            (name, section + '.' + key),
                            ((item.get('resources') or {}).get(section) or {}).get(key),
                        )

    try:
        left, right = dict(fields(old)), dict(fields(new))
        return [
            dict(label=k[1], container=clean(k[0]), before=clean(left.get(k)), after=clean(right.get(k)))
            for k in sorted(left.keys() | right.keys())
            if left.get(k) != right.get(k)
        ][:20]
    except (TypeError, ValueError, AttributeError):
        return []


def capture(obj, data, table):
    from sqlalchemy import inspect

    after = data.get('after_state') or {}
    payload = data.get('request_payload') or {}
    preview = payload.get('platform_preview') or {} if isinstance(payload, dict) else {}
    args = payload.get('arguments') or {} if isinstance(payload, dict) else {}
    details = dict(data)
    if isinstance(data.get('scan_result'), dict):
        for k in ('critical', 'high'):
            if type(data['scan_result'].get(k)) is int:
                details[k] = data['scan_result'][k]
    details.update(
        image_ref=data.get('image_ref') or data.get('target_image_ref'),
        version=data.get('version_number') or data.get('version'),
        attempt=data.get('attempt_count'),
    )
    if isinstance(after, dict) and isinstance(preview, dict) and isinstance(args, dict):
        details.update(
            request=after.get('request'),
            actual=after.get('actual'),
            changes=data.get('_log_changes') or preview.get('changes'),
            controller=args.get('name'),
            container=args.get('container_name') or args.get('container'),
            kind=args.get('kind')
            or data.get('kind')
            or (payload.get('kind') if isinstance(payload, dict) else None),
        )
    for key in (
        'operation_status',
        'creation_status',
        'desired_state',
        'execution_status',
        'status',
        'phase',
        'enabled',
    ):
        if key in data:
            history = inspect(obj).attrs[key].history
            if history.has_changes():
                details.update(previous=history.deleted[0] if history.deleted else None, current=data[key])
                break
    action = data.get('action_type')
    if table == 'operation_audits' and data.get('resource_type') == 'controller':
        action = 'controller_update'
        details.update(
            controller=data.get('resource_name'),
            request='accepted'
            if data.get('execution_status') == 'succeeded' and payload.get('changed_fields')
            else data.get('execution_status'),
            actual='unknown',
        )
    if table == 'instances':
        action = next(
            (
                v
                for v in (details.get('current'), details.get('previous'), data.get('operation_status'))
                if v in ACTIONS
            ),
            None,
        )
    details.update(
        action=action,
        owner=data.get('target_name_snapshot'),
        model_kind=data.get('kind'),
        tool=data.get('tool_name'),
    )
    name = next(
        (
            data.get(k)
            for k in (
                'resource_name',
                'username',
                'name',
                'model_name',
                'title',
                'original_filename',
                'target_image_ref',
                'image_ref',
                'collection_name',
                'tool_name',
            )
            if data.get(k)
        ),
        None,
    )
    return dict(
        business=snapshot(details),
        resource_name=name,
        actor_name=data.get('actor_name_snapshot'),
        actor_kind=data.get('actor_role_snapshot') or details.get('actor_kind'),
    )


def describe(module, stage, outcome, code, attrs, b):
    category = (
        'system'
        if module in ('alerts', 'system', 'monitoring', 'observability', 'jobs', 'namespace', 'dependency')
        else 'business'
    )
    title = STAGES.get(stage, MODULES.get(module, '系统') + '状态更新')
    kind = {
        'auth': 'authentication',
        'instance': 'instance',
        'instances': 'instance',
        'agent': 'agent',
        'tool': 'agent',
        'model': 'agent',
        'approval': 'agent',
        'platform': 'controller',
        'knowledge': 'rag',
        'ingestion': 'rag',
        'index': 'rag',
        'embedding': 'rag',
        'build': 'task',
        'registry': 'task',
        'jobs': 'task',
        'report': 'task',
        'snapshot': 'task',
        'monitoring': 'dependency',
        'alerts': 'dependency',
        'observability': 'dependency',
        'system': 'dependency',
    }.get(module, 'general')
    action = b.get('action')
    if module == 'dependency':
        kind = 'dependency'
    if stage == 'operation_audits' and b.get('kind') == 'Pod':
        kind = 'dependency'
    if stage in ('instances', 'operation_audits'):
        title = ACTIONS.get(action, title)
        if action in ACTIONS and '实例' in title:
            kind = 'instance'
        if b.get('changes') and not action:
            title = '更新控制器配置'
    if module == 'rag':
        kind = 'rag'
    if stage == 'operation_audits' and b.get('actual') and b.get('actual') not in ('pending', 'unknown'):
        title += ' · 生效核验'
    if stage in ('query_embedding', 'dense_search', 'bm25_search', 'reranker'):
        kind = 'rag'
    if stage in ('request', 'authentication'):
        route = attrs.get('route') or ''
        title = (
            '站内通知查询'
            if route.endswith('/logs/notifications')
            else '日志中心请求'
            if '/logs/' in route
            else '助手请求'
            if '/agent/' in route
            else '接口请求'
        )
        category = 'technical'
        if code in AUTH or b.get('http_status') in (401, 403):
            kind = 'authentication'
            category = 'system'
    if module == 'agent' and stage not in STAGES and outcome == 'succeeded':
        category = 'technical'
    if stage in ('dispatch_result', 'model_call') and outcome == 'succeeded':
        category = 'technical'
    return category, title, kind


def prepare(values, attrs):
    stage = values['stage_code']
    b = snapshot(
        {**(attrs.get('business') or {}), **{k: attrs[k] for k in FIELDS if attrs.get(k) is not None}}
    )
    b['source'] = (
        'agent'
        if values.get('run_id')
        else b.get('source')
        or (
            'http'
            if values.get('http_request_id')
            else 'worker'
            if values['module'] in ('jobs', 'alerts', 'system')
            else 'unknown'
        )
    )
    if values.get('http_status'):
        b['http_status'] = values['http_status']
    category, title, _ = describe(
        values['module'],
        values['stage_code'],
        values['outcome'],
        values.get('error_code'),
        values['attributes'],
        b,
    )
    semantic = (b.get('action') or values['stage_code'] or 'update').upper()
    if values['stage_code'] == 'instances' and b.get('action'):
        semantic = 'INSTANCE_' + semantic
    if (
        stage == 'operation_audits'
        and b.get('action') == 'controller_update'
        and values.get('outcome') == 'submitted'
    ):
        b['actual'] = 'unknown'
    if stage == 'personal_model_versions' and values['level'] == 'INFO':
        category = 'technical'
    if values.get('operation_id') and stage == 'instances' and values['level'] == 'INFO':
        category = 'technical'
    if stage == 'request' and values.get('error_code') in AUTH:
        semantic = values['error_code']
    values.update(
        category=category,
        semantic_code=semantic[:96],
        business=b,
        actor_name=(clean(attrs.get('actor_name')) or '')[:128] or None,
        resource_name=clean(
            attrs.get('resource_name') or b.get('model_name') or b.get('pod_name') or b.get('job_name')
        ),
        message=title + ' · ' + LABELS.get(values['outcome'], '状态变更'),
    )


def enrich(db, rows):
    if not rows:
        return

    def fetch(model, ids, *cols):
        if not ids:
            return {}
        if db.get_bind().dialect.name == 'sqlite' and not sa.inspect(db.connection()).has_table(
            model.__tablename__
        ):
            return {}
        return {
            str(row[0]): row[1:] for row in db.execute(sa.select(model.id, *cols).where(model.id.in_(ids)))
        }

    def number_key(r, kind):
        v = r.get('resource_id')
        return int(v) if r.get('resource_type') == kind and str(v).isdigit() and len(str(v)) <= 18 else None

    doc_ids = {
        number_key(r, 'knowledge_documents') or (r.get('business') or {}).get('document_id') for r in rows
    }
    docs = fetch(
        KnowledgeDocument, doc_ids - {None}, KnowledgeDocument.title, KnowledgeDocument.owner_user_id
    )
    builds = fetch(
        ImageBuildTask,
        {number_key(r, 'image_build_tasks') for r in rows} - {None},
        ImageBuildTask.target_image_ref,
    )
    op_ids = {r['operation_id'] for r in rows if r.get('operation_id')}
    operations = {}
    if op_ids and (
        db.get_bind().dialect.name != 'sqlite' or sa.inspect(db.connection()).has_table('operation_audits')
    ):
        operations = {
            o.operation_id: o
            for o in db.execute(
                sa.select(
                    OperationAudit.operation_id,
                    OperationAudit.resource_name,
                    OperationAudit.action_type,
                    OperationAudit.actor_name_snapshot,
                    OperationAudit.target_name_snapshot,
                    OperationAudit.target_user_id,
                    OperationAudit.namespace_snapshot,
                ).where(OperationAudit.operation_id.in_(op_ids))
            )
        }
    instances = fetch(
        Instance,
        {
            int(r['resource_id'])
            for r in rows
            if r.get('resource_type') in ('instances', 'instance')
            and str(r.get('resource_id')).isdigit()
            and len(str(r['resource_id'])) <= 18
        },
        Instance.name,
        Instance.user_id,
    )
    runs = fetch(
        AgentRun, {r['run_id'] for r in rows if r.get('run_id')}, AgentRun.model_name, AgentRun.user_id
    )
    models = fetch(
        PersonalModelVersion,
        {
            r['resource_id']
            for r in rows
            if r.get('resource_type') in ('personal_model_versions', 'personal_model_current')
            and r.get('resource_id')
        },
        PersonalModelVersion.model_name,
        PersonalModelVersion.version,
    )
    for r in rows:
        b = r['business'] = dict(r.get('business') or {})
        rid = str(r.get('resource_id'))
        op = operations.get(r.get('operation_id'))
        if op:
            r['resource_name'] = r.get('resource_name') or clean(op.resource_name)
            r['actor_name'] = r.get('actor_name') or clean(op.actor_name_snapshot)
            r['target_user_id'] = r.get('target_user_id') or op.target_user_id
            r['namespace'] = r.get('namespace') or clean(op.namespace_snapshot)
            b['owner'] = b.get('owner') or clean(op.target_name_snapshot)
            b['action'] = b.get('action') or clean(op.action_type)
        doc = docs.get(str(number_key(r, 'knowledge_documents') or b.get('document_id')))
        if doc:
            r['resource_name'] = r.get('resource_name') or clean(doc[0])
            r['target_user_id'] = r.get('target_user_id') or doc[1]
        if r.get('resource_type') == 'image_build_tasks' and rid in builds:
            r['resource_name'] = r.get('resource_name') or clean(builds[rid][0])
        if r.get('resource_type') in ('instances', 'instance') and rid in instances:
            name, owner = instances[rid]
            r['resource_name'] = r.get('resource_name') or clean(name)
            r['target_user_id'] = r.get('target_user_id') or owner
        if r.get('run_id') in runs:
            name, owner = runs[r['run_id']]
            b['model_name'] = b.get('model_name') or clean(name)
            r['target_user_id'] = r.get('target_user_id') or owner
        if rid in models and r.get('resource_type') in ('personal_model_current', 'personal_model_versions'):
            r['resource_name'] = r.get('resource_name') or clean(models[rid][0])
            b['version'] = models[rid][1]
    users = fetch(
        User, {r[k] for r in rows for k in ('actor_user_id', 'target_user_id') if r.get(k)}, User.username
    )
    for r in rows:
        r['actor_name'] = r.get('actor_name') or clean(users.get(str(r.get('actor_user_id')), (None,))[0])
        b = r['business']
        b['owner'] = b.get('owner') or clean(users.get(str(r.get('target_user_id')), (None,))[0])


def public(row):
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name != 'active_key'}


def present(db, events):
    rows = [public(e) for e in events]
    for r in rows:
        r['name_source'] = 'snapshot' if r.get('resource_name') else 'lookup'
    enrich(db, rows)
    for r in rows:
        b = r['business']
        attrs = r['attributes'] or {}
        if r['http_status']:
            b['http_status'] = r['http_status']
        category, title, kind = describe(
            r['module'], r['stage_code'], r['outcome'], r['error_code'], attrs, b
        )
        source = b.get('source') or ('agent' if r['run_id'] else 'unknown')
        actor = r['actor_name'] or (
            '未认证请求' if r['http_status'] == 401 else '系统任务' if source == 'worker' else '来源未确认'
        )
        if source == 'agent':
            actor += ' · AI 助手'
        if r['stage_code'] == 'request':
            r['resource_name'] = title
            if '/logs/' in (attrs.get('route') or ''):
                r['module'] = 'logs'
        if r.get('run_id') and not r.get('resource_name'):
            r['resource_name'] = b.get('model_name')
        if r.get('error_code') in AUTH:
            kind = 'authentication'
        if b.get('tool') and r['module'] in ('tool', 'agent'):
            title += ' · ' + b['tool']
        r.update(
            category=r['category'] or category,
            module_label=MODULES.get(r['module'], '平台服务'),
            event_title=title,
            description=title + ' · ' + AUTH.get(r['error_code'], LABELS.get(r['outcome'], '状态变更')),
            actor=dict(kind=b.get('actor_kind') or source, display_name=actor),
            resource=dict(
                type=r['resource_type'],
                display_name=r['resource_name'] or b.get('controller') or b.get('owner'),
            ),
            outcome_label=LABELS.get(r['outcome'], '状态变更'),
            detail_kind=kind,
        )
    return rows


def utc_json(obj):
    if isinstance(obj, datetime):
        return (obj if obj.tzinfo else obj.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()
    if isinstance(obj, dict):
        return {k: utc_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [utc_json(v) for v in obj]
    return obj
