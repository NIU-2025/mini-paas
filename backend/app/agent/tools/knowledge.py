from app.agent.tools.registry import Tool
from app.agent.prompts.manager import knowledge_available
from app.core.config import settings
from app.knowledge.search_schema import Search, AdminSearch, Metrics, AdminMetrics

TOOLS = {'search_knowledge', 'get_report_metrics'}


def search(db, user, args):
    from app.knowledge.retriever import KnowledgeRetriever
    return KnowledgeRetriever(db, user).search(args)


def metrics(db, user, args):
    from app.knowledge.reports.service import metrics_for
    return metrics_for(db, user, args)


def register(registry):
    if not knowledge_available():
        return
    roles = frozenset({'user', 'admin'})
    registry.register(Tool('search_knowledge', '检索授权文档、历史报告和运维知识', Search, search, roles,
                           resource_scope='knowledge', admin_input_schema=AdminSearch,
                           timeout_seconds=settings.knowledge_search_timeout_seconds))
    if settings.knowledge_report_enabled:
        registry.register(Tool('get_report_metrics', '按自然周期查询报告的精确统计和实例事实', Metrics, metrics, roles,
                               resource_scope='knowledge', admin_input_schema=AdminMetrics,
                               timeout_seconds=settings.knowledge_search_timeout_seconds))
