"""Prioritize complete, authorized tool schemas inside the existing token ceiling."""
import re
from app.core.config import settings
from app.core.token_budget import count_object
from app.schemas.platform_action import WRITES

OPS = re.compile(r'前后端|平台服务|服务器|控制器|工作负载|异常|故障|诊断|后端|前端|快照|定时任务|副本|调度|存储卷|失败任务|模型服务|迁移状态|操作编号|操作结果|操作状态|刚才的操作|上次操作|断线|生效|每天|每周|凌晨|平台操作|暂停|恢复运行|backend|frontend|deployment|statefulset|cronjob|pod|pvc|pv\b|embedding|qdrant|mysql|postgresql',re.I)
ADVICE = re.compile(r'什么是|是什么|教程|文档|如何|怎么操作|不要执行|只问|仅解释')
CHANGE = re.compile(r'调至|改|换|更新|升级|设置|调整|扩容|缩容|暂停|恢复|删除|删掉|停用|启用|切到|设为|切换|变更|扩到|缩到|重设|scale',re.I)


def platform_question(question):
    if re.search(r'什么是|教程|根据文档|知识库文档|原理|语法|区别|如何使用|怎么使用|^解释', question):
        return False
    return bool(OPS.search(question) or any(entry.split(':',1)[-1].strip() in question
                for entry in settings.workload_controller_allowlist.split(',') if ':' in entry))


def priorities(question):
    choices = [
        (r'失败任务|任务失败|失败的任务','list_recent_failed_tasks'),
        (r'模型服务|embedding|rerank|llm|迁移状态','get_model_service_status'),
        (r'操作|上次|刚才|断线|生效','get_platform_operation_status'),
        (r'pvc|pv\b|存储|卷','list_storage_resources get_storage_resource_detail'),
        (r'异常|pod|工作负载','list_abnormal_workloads get_workload_pod_detail get_pod_owner'),
        (r'原因|为什么|诊断|故障|失败|异常','diagnose_platform_workload'),
        (r'日志','get_workload_pod_logs'),
        (r'事件','get_pod_events'),
        (r'镜像|版本|image','prepare_controller_image_update'),
        (r'cpu|内存|资源|request|limit','prepare_controller_resource_update'),
        (r'副本|扩|缩|scale','prepare_deployment_scale'),
        (r'暂停|恢复|停用|启用','prepare_cronjob_suspend_update'),
        (r'调度|每天|每周|cron|几点|凌晨','prepare_cronjob_schedule_update'),
        (r'删','prepare_abnormal_platform_pod_delete'),
    ]
    result = []
    if platform_question(question):
        if CHANGE.search(question) and not ADVICE.search(question):
            if '删' in question and re.search('pod|异常',question,re.I):
                result += ['get_workload_pod_detail','prepare_abnormal_platform_pod_delete','list_abnormal_workloads']
            else:
                result += ['get_platform_controller_detail']
                for pattern,names in choices:
                    if names in WRITES and re.search(pattern,question,re.I):
                        result.append(names)
                result.append('list_platform_controllers')
        for pattern,names in choices:
            if re.search(pattern,question,re.I):
                result.extend(names.split())
        result += ['list_platform_controllers','get_platform_controller_detail','diagnose_platform_workload']
    return list(dict.fromkeys(result))


def compact(schema):
    if isinstance(schema,list):
        return [compact(v) for v in schema]
    if not isinstance(schema,dict):
        return schema
    return {k:compact(v) for k,v in schema.items() if k!='title' or isinstance(v,dict)}


def select_tools(tools,roles,question,domains,priority=()):
    from .logs import TRIGGER, NAMES
    if 'admin' in roles and TRIGGER.search(question):
        tools = [t for t in tools if t.risk_level=='readonly']
        preferred = list(NAMES)
        for pattern, name in [(r'run_id|助手|Agent|运行失败|分析\s*run', 'diagnose_agent_run'),
                              ('异常组','get_error_group_detail'),('event_id|incident_id|alert_id','get_log_event_detail'),
                              ('关联事件','get_correlated_events'),('错误统计','get_error_statistics')]:
            if re.search(pattern,question,re.I):
                preferred.insert(0,name)
    else:
        tools = [t for t in tools if t.name not in NAMES]
        preferred = priorities(question)
    if 'platform_maintenance' in domains and not preferred:
        preferred.extend(['list_platform_controllers','get_platform_controller_detail','list_abnormal_workloads',
                          'get_workload_pod_detail','diagnose_platform_workload'])
    if 'instance_write' in domains or '实例' in question:
        preferred.extend(['plan_instance_operations','list_my_instances','get_instance_options',
                          'get_my_resource_quota','list_available_images','get_instance_detail','get_instance_logs'])
    if 'image_build' in domains or '构建' in question:
        preferred.extend(t.name for t in tools if t.resource_scope=='platform')
    if 'knowledge' in domains:
        preferred.extend(['search_knowledge','get_report_metrics'])
    if re.search(r'Prometheus|采集目标',question,re.I):
        preferred.append('get_prometheus_targets_health')
    if re.search(r'集群|命名空间',question):
        preferred.extend(['get_cluster_overview','list_cluster_pods','get_namespace_detail'])
    if '用户' in question:
        preferred.extend(['get_platform_user_count','get_user_resource_quota'])
    if '节点' in question or '监控' in question:
        preferred.extend(t.name for t in tools if 'node' in t.name or 'cluster' in t.name)
    if '日志' in question or '组件' in question or 'kube-system' in question:
        preferred.extend(['get_instance_logs','get_kubernetes_components_health','get_kubernetes_component_logs'])
    if '配额' in question:
        preferred.extend(['get_my_resource_quota','get_user_resource_quota'])
    if '趋势' in question or '历史' in question:
        preferred.extend(t.name for t in tools if 'metrics' in t.name)
    preferred = list(priority) + preferred
    selected, schemas = [], []
    allow_change = bool(platform_question(question) and CHANGE.search(question) and not ADVICE.search(question))
    for tool in sorted(tools,key=lambda t:preferred.index(t.name) if t.name in preferred else len(preferred)):
        if tool.name in WRITES and (not allow_change or tool.name not in preferred):
            continue
        schema = tool.admin_input_schema if 'admin' in roles and tool.admin_input_schema else tool.input_schema
        entry = {'type':'function','function':{'name':tool.name,'description':tool.description,
                                                'parameters':compact(schema.model_json_schema())}}
        if count_object([*schemas,entry]) <= settings.internal_budget_tools_tokens:
            schemas.append(entry)
            selected.append(tool)
    return selected, schemas


        
