import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessageChunk, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import chat
from app.agent.tools.knowledge import grounded_answer, question_kind, search_arguments
from app.core.config import settings


class KnowledgeChat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.multiple(
            settings, knowledge_retrieval_enabled=True, knowledge_report_enabled=True,
            embedding_model='offline', embedding_dimensions=4096, qdrant_api_key='offline',
            qdrant_url='http://mock', image_build_enabled=True, agent_context_token_budget=16000,
            llm_max_output_tokens=2048, knowledge_context_max_tokens=8000, knowledge_max_searches_per_run=1,
        ))
        for name in ('create_trace', '_set_prompt_version', '_check_cancel'):
            self.enterContext(patch.object(chat, name, return_value=None))
        self.finish = self.enterContext(patch.object(chat, '_finish', return_value=True))
        self.context = self.enterContext(patch.object(chat, '_context'))
        self.dispatch = self.enterContext(patch.object(chat, '_dispatch'))
        self.llm = self.enterContext(patch.object(chat, 'ChatOpenAI')).return_value
        self.llm.bind.return_value.ainvoke = AsyncMock(return_value=AIMessageChunk(
            content='{"domains":["readonly"],"ambiguous":false}'))

    async def ask(self, question, answer, *, data=None, live=False):
        self.context.return_value = ({'admin'}, [('user', question)], None, [], [], 0)
        self.dispatch.return_value = dict(ok=True, tool_name='get_cluster_overview' if live else 'search_knowledge',
                                          data=data)
        seen = []

        async def stream(messages):
            seen.append(list(messages))
            if live and len(seen) == 1:
                yield AIMessageChunk(content='', tool_calls=[{'id': 'live1', 'name': 'get_cluster_overview', 'args': {}}])
            else:
                yield AIMessageChunk(content=answer)

        self.llm.bind_tools.return_value.astream.side_effect = stream
        queue = asyncio.Queue()
        await chat._run(1, 'conversation', 'run', queue, InMemorySaver())
        events = []
        while (item := queue.get_nowait()) is not None:
            events.append(item)
        self.assertEqual(events[-1][0], 'run_completed', events)
        text = ''.join(e['content'] for name, e in events if name == 'message_delta')
        self.assertEqual(self.finish.call_args.args[4], text)
        return text, seen, events[-1][1]['sources']

    async def test_admin_search_precedes_first_answer_and_citations_are_real(self):
        data = dict(status='available', hits=[dict(content='镜像使用分层存储', doc_id=4, title='面试题')])
        text, seen, sources = await self.ask('Docker 镜像的原理是什么？', '分层存储 [K1] [K99]', data=data)
        self.dispatch.assert_called_once()
        self.assertEqual(self.dispatch.call_args.args[3]['name'], 'search_knowledge')
        self.assertIsInstance(seen[0][-1], ToolMessage)
        hit = json.loads(seen[0][-1].content)['data']['hits'][0]
        self.assertEqual(hit['content'], '镜像使用分层存储')
        self.assertEqual(sources, [dict(doc_id=4, title='面试题', source_id='K1')])
        self.assertIn('[K1]', text)
        self.assertNotIn('[K99]', text)

    async def test_document_no_match_never_streams_made_up_content(self):
        text, _, sources = await self.ask('总结上传的文档 ID 42 中的面试题', '根据上传文档，答案是伪造的 [K1]',
                                          data=dict(status='no_match', hits=[]))
        call = self.dispatch.call_args.args[3]
        self.assertEqual(call['args']['doc_id'], 42)
        self.assertEqual(call['args']['source_type'], 'upload')
        self.assertIn('没有找到相关内容', text)
        self.assertNotIn('伪造', text)
        self.assertNotIn('[K1]', text)
        self.assertFalse(sources)

    async def test_no_data_and_unavailable_distinguish_general_knowledge(self):
        for status, label in [('no_data', '没有找到相关内容'), ('unavailable', '暂不可用')]:
            text, _, sources = await self.ask('什么是 RAG？', '检索增强生成', data=dict(status=status, hits=[]))
            self.assertIn(label, text)
            self.assertIn('模型自身的通用知识', text)
            self.assertIn('检索增强生成', text)
            self.assertFalse(sources)

    async def test_live_uses_business_tool(self):
        text, seen, _ = await self.ask('查询 Kubernetes 集群当前 CPU 使用率', '使用率为 20%',
                                       data={'cpu': 20}, live=True)
        self.assertEqual(text, '使用率为 20%')
        self.assertEqual(len(seen), 2)
        self.dispatch.assert_called_once()
        self.assertEqual(self.dispatch.call_args.args[3]['name'], 'get_cluster_overview')

    async def test_search_obeys_tool_and_context_limits(self):
        with patch.object(settings, 'agent_max_tool_calls', 0):
            text, _, sources = await self.ask('解释 LangChain', '不应执行')
            self.assertIn('上限', text)
            self.assertFalse(sources)
        with patch.object(settings, 'agent_context_token_budget', 64):
            text, _, sources = await self.ask('总结这份文档', '编造的回答 [K1]')
            self.assertIn('暂不可用', text)
            self.assertFalse(sources)
        self.dispatch.assert_not_called()

    def test_unsupported_answer_falls_back_to_actual_excerpt(self):
        text = grounded_answer('没有依据的结论 [K3]', 'document', 'available',
                               [{'source_id': 'K1', 'content': '面试时间是周二'}])
        self.assertIn('[K1] 面试时间是周二', text)
        self.assertNotIn('没有依据', text)

    async def test_disabled_document_search(self):
        with patch.object(settings, 'knowledge_retrieval_enabled', False):
            text, _, _ = await self.ask('总结面试题.docx', '根据文档 [K1]')
        self.dispatch.assert_not_called()
        self.assertIn('暂不可用', text)
        self.assertNotIn('[K1]', text)

    def test_routes(self):
        for question in ('什么是 Docker', 'Kubernetes 的原理', '解释 LangChain', 'RAG 是什么'):
            self.assertEqual(question_kind(question), 'technical')
        for question in ('提取附件里的地址', '请总结《面试题》', '知识库里有哪些文章', '按上传的文档解释 Pod 状态'):
            self.assertEqual(question_kind(question), 'document')
        for question in ('当前 Pod 状态', '查看我的配额', '重启 nginx 实例', '集群内存', '查看 Prometheus 采集目标',
                         '现在 Kubernetes 集群状态如何', '我的 Docker 实例状态是什么'):
            self.assertEqual(question_kind(question), 'live')
        self.assertIsNone(question_kind('你好'))
        self.assertIsNone(question_kind('上周的 CPU 使用率周报'))
        self.assertEqual(len(search_arguments('长' * 1200)['query']), 1000)
