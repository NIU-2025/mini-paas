import re

from app.agent.tools.registry import Tool
from app.agent.prompts.manager import knowledge_available
from app.core.config import settings
from app.knowledge.search_schema import Search, AdminSearch, Metrics, AdminMetrics

TOOLS = {'search_knowledge', 'get_report_metrics'}

_DOCUMENT = re.compile(
    r'知识库|文档|手册|资料|附件|上传(?:的|过|了|文件)|《[^》]+》|(?:总结|概括|提取|阅读|分析|解读|归纳|整理).{0,20}(?:文件|文章|论文|面试题)'
    r'|\.(?:docx?|pdf|md|txt|xlsx?|pptx?|csv)(?![a-z])|\b(?:uploaded|documents?|knowledge base)\b', re.I)
_TECH = re.compile(
    r'docker|kubernetes|k8s|langchain|langgraph|(?<![a-z])rag(?![a-z])|prometheus|grafana|qdrant|redis|nginx'
    r'|mysql|postgresql|linux|python|java|fastapi|embedding|llm|向量|大模型|检索增强|容器|pod|helm|kubectl'
    r'|deployment|statefulset|cronjob|微服务|数据库|算法|编程|机器学习|深度学习|负载均衡|网络协议|接口设计'
    r'|向量检索|人工智能|分布式|缓存|消息队列|中间件|前端|后端|操作系统|tcp|http|grpc|git|golang|rust|sql|vue|react', re.I)
_RESOURCE = re.compile(
    r'集群|节点|实例|容器|工作空间|命名空间|配额|内存|磁盘|镜像|资源|pod|cpu|k8s|kubernetes|prometheus|namespace', re.I)
_LIVE = re.compile(
    r'当前|现在|实时|我的|我们|最近|过去|今天|刚才|查询|查看|列出|检查|帮我看|状态|正常吗|健康|剩余|还有|多少|用量'
    r'|占用|使用率|使用情况|负载|趋势|日志|事件|故障|异常|失败|告警|排查|跑了|运行中|status|usage|metrics'
    r'|pending|notready|crashloopbackoff|imagepullbackoff|events', re.I)
_ACTION = re.compile(r'创建|启动|停止|重启|删除|构建|发布|启用|禁用|搭建|部署|create|start|stop|restart|delete|build', re.I)
_EXPLAIN = re.compile(r'什么是|是什么|如何|怎么|原理|区别|机制|教程|语法|介绍|解释|举例|what is|how (?:to|does)', re.I)
_CURRENT = re.compile(r'当前|现在|实时|我的|我们|最近|过去|今天|刚才|剩余|可用|还剩|current|my\s', re.I)


def platform_user_question(question):
    return bool(re.search(r'(?:用户总数|用户数量|注册用户数|用户人数)|'
                          r'(?:平台|系统|注册).{0,24}(?:用户.{0,8}(?:多少|几个|数量|总数)|人数|(?:多少|几个).{0,8}(?:用户|人))|'
                          r'(?:多少|几个).{0,12}(?:用户|注册)', question, re.I))


def question_kind(question):
    """Route the current turn only. Platform commands and live observations keep their own tools."""
    from app.agent.tools.selection import platform_question
    if platform_user_question(question):
        return 'live'
    if _DOCUMENT.search(question) and not re.search(r'知识库.{0,8}(?:快照|定时任务|迁移状态|控制器)', question):
        return 'document'
    if platform_question(question):
        return 'live'
    if re.search(r'周报|月报|上周|上个月|快照', question):
        return None
    if _RESOURCE.search(question):
        if _CURRENT.search(question) or re.search(r'状态(?:是|为)?什么|状态如何|运行得?怎么样|有多少|使用率是多少', question):
            return 'live'
        if not _EXPLAIN.search(question):
            if _LIVE.search(question) or _ACTION.search(question) or re.search(r'配额|内存|cpu|实例|集群', question, re.I):
                return 'live'
    if _TECH.search(question):
        return 'technical'
    return None


def search_arguments(question):
    args = {'query': question.strip()[:1000]}
    match = re.search(r'(?:文档\s*(?:ID|编号|#)|doc_id)\s*[:：=#]?\s*([1-9]\d{0,18})(?!\d)', question, re.I)
    if match and int(match[1]) < 2**63:
        args['doc_id'] = int(match[1])
    if '上传' in question:
        args['source_type'] = 'upload'
    return args


def grounded_answer(text, kind, status, evidence):
    """Only citations from packed, authorized evidence may reach the stream or history."""
    no_match = '知识库中没有找到相关内容。'
    general = '以下回答来自模型自身的通用知识。'
    unavailable = '知识库检索暂不可用。'
    if status == 'forbidden':
        return '没有权限访问该知识库内容。'
    if evidence and no_match not in text and general not in text:
        valid = {hit['source_id'] for hit in evidence}
        text = re.sub(r'\[(K\d+)\]', lambda m: m[0] if m[1] in valid else '', text)
        if any(f'[{key}]' in text for key in valid):
            return text
        return '无法确认检索到的内容可以回答该问题。'
    reason = no_match if status in ('no_data', 'no_match') or evidence else unavailable
    if kind == 'document':
        return reason + '无法根据上传文档作答。'
    text = text.replace(no_match, '').replace(general, '').replace(unavailable, '').strip()
    if not text or re.search(r'\[K\d+\]|上传|文档|资料中|知识库|根据.{0,16}(?:文件|手册)|《.+》', text):
        return reason + '无法确认文档中的具体内容。'
    return f'{reason}\n\n{general}\n\n{text}'



class GroundedStream:
    """Buffer complete paragraphs and release only text carrying an authorized citation."""
    def __init__(self, kind, status, evidence):
        self.kind, self.status, self.evidence = kind, status, evidence
        self.valid = {h['source_id'] for h in evidence}
        self.buffer = ''
        self.emitted = ''

    def feed(self, text, final=False):
        self.buffer += text
        parts = self.buffer.split('\n')
        self.buffer = '' if final else parts.pop()
        output = ''
        for part in parts:
            if not part.strip():
                continue
            if self.valid:
                # Reject malformed or unknown bracketed references, not only [K99].
                clean = re.sub(r'\[[^\]\n]*\]', lambda m: m[0] if m[0][1:-1] in self.valid else '', part)
                if re.search(r'无法(?:根据|确定|确认)|没有(?:找到|相关|足够)|缺乏(?:依据|证据)', clean):
                    output += '无法确认检索资料能够回答该问题。\n'
                    continue
                if re.search(r'\[[^\]]*$', clean):
                    continue
                if not any(f'[{key}]' in clean for key in self.valid):
                    continue
            else:
                clean = part.strip()
                if re.search(r'\[|\]|上传|文档|资料中|知识库|根据.{0,16}(?:文件|手册)|《.+》', clean):
                    continue
            output += clean + '\n'
        self.emitted += output
        return output

    def finish(self):
        output = self.feed('', final=True)
        if not self.emitted.strip():
            fallback = grounded_answer('', self.kind, self.status, self.evidence)
            self.emitted += fallback
            output += fallback
        return output

def search(db, user, args):
    from app.knowledge.retriever import KnowledgeRetriever
    from app.services.agent_model_binding import resolve_run_model
    run_id = db.info.get('agent_run_id')
    snapshot = resolve_run_model(db, user.id, run_id, 'reranker', optional=True)
    return KnowledgeRetriever(db, user, reranker_snapshot=snapshot).search(args, platform=True)


def metrics(db, user, args):
    from app.knowledge.reports.service import metrics_for
    return metrics_for(db, user, args)


def register(registry, *, catalog=False):
    available = knowledge_available()
    if not available and not catalog:
        return
    roles = frozenset({'user', 'admin'})
    registry.register(Tool('search_knowledge', '检索授权的上传文档、技术知识和历史报告', Search, search, roles,
                           resource_scope='knowledge', enabled=available, admin_input_schema=AdminSearch,
                           timeout_seconds=settings.knowledge_search_timeout_seconds))
    if settings.knowledge_report_enabled or catalog:
        registry.register(Tool('get_report_metrics', '按自然周期查询报告的精确统计和实例事实', Metrics, metrics, roles,
                               resource_scope='knowledge', enabled=available and settings.knowledge_report_enabled, admin_input_schema=AdminMetrics,
                               timeout_seconds=settings.knowledge_search_timeout_seconds))
