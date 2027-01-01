import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import tiktoken
from langchain_core.messages import AIMessage, AIMessageChunk
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import chat
from app.agent.prompts import intent_router
from app.agent.prompts.manager import DOMAIN_FILES, load_prompt
from app.core.config import settings


def response(domains, ambiguous=False):
    return AIMessage(content=json.dumps({'domains': domains, 'ambiguous': ambiguous}),
                     usage_metadata={'input_tokens': 8, 'output_tokens': 2, 'total_tokens': 10})


class IntentRouting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        client = MagicMock(aclose=AsyncMock())
        self.enterContext(patch('app.core.model_transport.checked_clients', return_value=(MagicMock(), client)))
        self.enterContext(patch('app.agent.chat._saved_message_time', return_value=None))
        self.enterContext(patch.object(chat, '_bound_llm')).return_value.endpoint = 'https://offline.example/v1'
        self.enterContext(patch.multiple(
            settings, knowledge_retrieval_enabled=True, knowledge_report_enabled=True,
            embedding_model='offline', embedding_dimensions=4096, qdrant_api_key='offline',
            qdrant_url='http://mock', image_build_enabled=True, agent_context_token_budget=16000,
            llm_max_output_tokens=2048, knowledge_context_max_tokens=8000,
        ))
        self.context = self.enterContext(patch.object(chat, '_context'))
        self.version = self.enterContext(patch.object(chat, '_set_prompt_version'))
        self.finish = self.enterContext(patch.object(chat, '_finish', return_value=True))
        self.trace = MagicMock(trace_id='test')
        self.enterContext(patch.object(chat, 'create_trace', return_value=self.trace))
        for name in ('_check_cancel', '_set_trace'):
            self.enterContext(patch.object(chat, name))
        self.dispatch = self.enterContext(patch.object(chat, '_dispatch', return_value={
            'ok': True, 'tool_name': 'search_knowledge', 'data': {'status': 'no_data', 'hits': []}}))
        self.model = self.enterContext(patch.object(chat, 'ChatOpenAI')).return_value
        self.router = AsyncMock()
        self.model.bind.return_value.ainvoke = self.router

        async def stream(messages):
            yield AIMessageChunk(content='回答', usage_metadata={'input_tokens': 20, 'output_tokens': 4,
                                                            'total_tokens': 24})
        self.model.bind_tools.return_value.astream.side_effect = stream
        self.model.astream.side_effect = stream
        self.model.bind_tools.return_value.ainvoke = AsyncMock(return_value=AIMessage(
            content='', tool_calls=[{'name': 'finish_knowledge_search', 'args': {}, 'id': 'done'}]))

    async def run_turn(self, question, domains, *, recent=(), role='admin', approval=True):
        self.context.return_value = ({role}, [*recent, ('user', question)], None, ['private-memory'], [], 0)
        self.model.bind_tools.reset_mock()
        self.model.astream.reset_mock()
        self.router.reset_mock()
        self.router.return_value = response(domains)
        self.version.reset_mock()
        self.trace.reset_mock()
        queue = asyncio.Queue()
        await chat._run(1, 'conversation', 'run', queue, InMemorySaver() if approval else None)
        events = []
        while (item := queue.get_nowait()) is not None:
            events.append(item)
        self.assertEqual(events[-1][0], 'run_completed', events)
        self.assertNotIn('ambiguous', str(events))
        bound = self.model.bind_tools.return_value
        if bound.astream.call_args:
            self.messages = bound.astream.call_args.args[0]
        elif self.model.astream.call_args:
            self.messages = self.model.astream.call_args.args[0]
        else:
            self.messages = bound.ainvoke.call_args.args[0]
        self.schemas = self.model.bind_tools.call_args_list[0].args[0]
        self.tools = {s['function']['name'] for s in self.schemas}
        metadata = self.trace.update_trace.call_args.kwargs['metadata']
        actual = metadata['prompt_domains']
        prompt, version = load_prompt(actual)
        self.assertEqual(self.messages[0].content.split('\n\n【当前请求的服务端权限上下文】')[0], prompt)
        self.assertEqual(metadata['prompt_version'], version)
        self.version.assert_called_once_with('run', version)
        return actual

    async def platform_turn(self,question,handler,role='admin'):
        self.context.return_value = ({role}, [('user',question)],None,[],[],0)
        self.router.return_value = response(['knowledge'])
        self.dispatch.reset_mock()
        self.dispatch.side_effect = lambda u,c,r,call,event: handler(call['name'],call['args'])
        queue = asyncio.Queue()
        await chat._run(1,'conversation','run',queue,InMemorySaver())
        events = []
        while (item:=queue.get_nowait()) is not None:
            events.append(item)
        self.assertEqual(events[-1][0],'run_completed',events)
        text = ''.join(v['content'] for k,v in events if k=='message_delta')
        self.assertEqual(text,self.finish.call_args.args[4])
        return text

    async def test_resource_query_metrics(self):
        from app.agent.orchestration import LIST,METRIC
        from app.agent import controller_metrics as metrics
        from app.agent.tools.platform import build_registry
        from types import SimpleNamespace as NS
        rows=[dict(name=n,uid=n,namespace='test',kind='Deployment') for n in ('backend','frontend')]
        registry=build_registry()
        tool=registry.get(METRIC)
        self.assertNotIn(tool,registry.visible({'user'}))
        db=MagicMock()
        db.scalar.return_value=NS(status='active',roles=[NS(role_code='admin')])
        def pods(obj,kind):
            return [NS(metadata=NS(namespace='test',uid=n,name=n,labels={}),status=NS(phase='Running'),
                       spec=NS(containers=[NS(name='main',resources=NS(limits={'cpu':'200m','memory':'512Mi'}))]))
                    for n in (['one','two'] if obj.metadata.name=='backend' else ['three'])]
        samples=[dict(metadata=dict(namespace='test',name=n),window='15s',
                  containers=[dict(name='main',usage=dict(cpu=cpu,memory=mem))])
                  for n,cpu,mem in [('one','70m','200Mi'),('two','30m','100Mi'),('three','10m','50Mi')]]
        def handler(name,args):
            if name==LIST:
                return dict(ok=True,tool_name=name,data=dict(items=rows,total=2))
            if name==METRIC:
                data=tool.handler(db,NS(id=1),tool.input_schema.model_validate(args))
                return dict(ok=True,tool_name=name,data=data)
            raise AssertionError(name)
        with patch.object(metrics.controllers,'read',side_effect=lambda db,k,ns,n:NS(metadata=NS(uid=n,name=n,namespace=ns))), \
             patch.object(metrics.controllers,'related_pods',side_effect=pods),patch.object(metrics.client,'CustomObjectsApi'), \
             patch.object(metrics,'get_metrics',return_value=(samples,True)):
            text=await self.platform_turn('前后端的资源使用是多少',handler)
            self.assertIn('100m | 300 MiB | 2/2',text)
            self.assertIn('10m | 50 MiB | 1/1',text)
            self.assertNotIn('采集时间',text)
            self.router.assert_not_called()
            self.assertEqual(self.dispatch.call_count,3)
            samples.pop(1)
            text=await self.platform_turn('前后端分别使用了多少资源',handler)
            self.assertIn('部分合计 70m',text)
            self.assertIn('1/2',text)
            text=await self.platform_turn('前后端 CPU 使用率',handler)
            self.assertIn('不可计算',text)
            self.assertIn('5.00%',text)

    async def test_actual_controller_path(self):
        from app.agent.orchestration import LIST,DETAIL
        from app.services import system_logs
        rows = [dict(name=n,uid=n,namespace='test-ns',kind='Deployment') for n in ('backend','frontend')]
        def handler(name,args):
            if name==LIST:
                data = dict(items=rows,total=2)
            elif name==DETAIL:
                data = dict(**args,resource_version='1',containers=[dict(name='main',type='container',
                    image='registry.example:8080/'+args['name']+':v1',resources={'limits':{'memory':'256Mi'}})])
            else:
                return dict(ok=False,tool_name=name,error={'code':'MODEL_CONFIG'})
            return dict(ok=True,tool_name=name,data=data)

        with system_logs.bind(health={}):
            text = await self.platform_turn('目前前后端镜像用的是什么？',handler)
            self.assertEqual(self.dispatch.call_count,3)
            for row in rows:
                self.assertIn('registry.example:8080/'+row['name']+':v1',text)
            health = system_logs.context.get()['health']
            health['previous'] = health['business_context']
            text = await self.platform_turn('后端内存呢？',handler)
            self.assertEqual(self.dispatch.call_count,1)
            self.assertIn('256 MiB',text)
            self.assertNotIn('frontend',text)
            text = await self.platform_turn('查询当前后端镜像，并根据文档解释',handler)
            self.assertIn('backend:v1',text)
            self.assertIn('不可用',text)
        text = await self.platform_turn('backend的镜像地址是什么',handler,'user')
        self.assertIn('权限',text)
        self.dispatch.assert_not_called()

    async def test_supplement_preserves_partial_success(self):
        from app.agent.orchestration import LIST, DETAIL
        from app.agent.tools import selection
        rows = [dict(name=n,uid=n,namespace='ns',kind='Deployment') for n in ('backend','frontend')]
        def handler(name,args):
            if name==LIST:
                return dict(ok=True,tool_name=name,data=dict(items=rows,total=2))
            if args['name']=='frontend':
                return dict(ok=False,tool_name=name,error={'code':'FORBIDDEN'})
            return dict(ok=True,tool_name=name,data=dict(**args,resource_version='2',
                containers=[dict(type='init',name='init',image='repo.example/init:v2')]))
        original = selection.select_tools
        def limited(tools,roles,question,domains,priority):
            return original([t for t in tools if t.name==priority[0]],roles,question,domains,priority)
        with patch.object(selection,'select_tools',limited):
            text = await self.platform_turn('backend 和 frontend 的镜像地址是什么',handler)
        self.assertIn('repo.example/init:v2',text)
        self.assertIn('frontend：没有权限',text)
        self.assertEqual(self.dispatch.call_count,3)
        self.assertEqual([c.args[0][0]['function']['name'] for c in self.model.bind_tools.call_args_list],[LIST,DETAIL])

    async def test_controller_pages_and_failures(self):
        from app.agent.orchestration import LIST
        def handler(name,args):
            if name==LIST:
                start = (args['page']-1)*args['limit']
                items = [dict(namespace='ns',name=f'app-{i}',kind='Deployment') for i in range(start,min(start+args['limit'],25))]
                return dict(ok=True,tool_name=name,data=dict(total=25,items=items))
            return dict(ok=False,tool_name=name,error={'code':'FORBIDDEN'})
        text = await self.platform_turn('查询目前控制器有哪些',handler)
        self.assertIn('app-24',text)
        self.assertEqual(self.dispatch.call_count,2)
        with patch.object(settings,'agent_max_list_pages',1):
            text = await self.platform_turn('查询所有控制器',handler)
            self.assertIn('下一页',text)
            self.assertEqual(self.dispatch.call_count,1)

    async def test_scenarios(self):
        for question, predicted, expected in [
            ('查询目前集群有几个 Node', ['readonly'], ['readonly']),
            ('查询我的实例列表', ['readonly'], ['readonly']),
            ('某 Pod 为什么一直 Pending', ['monitoring', 'readonly'], ['readonly', 'monitoring', 'platform_maintenance']),
            ('查询 Node 最近一小时 CPU 使用趋势', ['monitoring'], ['monitoring']),
            ('查看某实例最近的日志', ['monitoring'], ['monitoring']),
            ('帮我创建一个 Ubuntu 实例', [], ['instance_write']),
            ('如何创建 Ubuntu 实例', ['instance_write'], []),
            ('帮我重启实例 test-01', ['instance_write'], ['instance_write']),
            ('帮我构建 Ubuntu 24.04 + SSH 镜像', [], ['image_build']),
            ('镜像应该如何构建', ['image_build'], []),
            ('总结我上传的面试题.docx', [], ['knowledge']),
            ('LangChain 的核心组件有哪些', [], ['knowledge']),
            ('上周平台运行情况怎么样', ['knowledge'], ['knowledge']),
            ('查询上周报告并分析当前集群状态', ['knowledge', 'readonly'], ['readonly', 'knowledge']),
            ('你好，介绍一下你自己', [], []),
        ]:
            with self.subTest(question=question):
                self.assertEqual(await self.run_turn(question, predicted), expected)
                if '上周' in question:
                    self.assertIn('get_report_metrics', self.tools)
                if question.startswith(('总结', 'LangChain')):
                    self.router.assert_not_called()
                    self.assertEqual(self.tools, {'search_knowledge'})
                if 'Pending' in question:
                    self.assertIn('diagnose_platform_workload', self.tools)

    async def test_registry_gates_are_independent_of_route(self):
        self.assertEqual(await self.run_turn('帮我构建镜像', ['image_build'], role='user'), [])
        self.assertNotIn('prepare_image_build', self.tools)
        self.assertNotIn('list_image_build_capabilities', self.tools)
        await self.run_turn('请创建实例', ['instance_write'], role='user')
        self.assertIn('plan_instance_operations', self.tools)
        self.assertEqual(await self.run_turn('请创建实例', ['instance_write'], approval=False), [])
        self.assertNotIn('plan_instance_operations', self.tools)
        self.assertNotIn('prepare_image_build', self.tools)
        with patch.object(settings, 'image_build_enabled', False), patch.object(settings, 'knowledge_retrieval_enabled', False):
            self.assertEqual(await self.run_turn('分析上传文档', ['image_build', 'knowledge']), [])
            self.assertNotIn('search_knowledge', self.tools)
            self.assertNotIn('get_report_metrics', self.tools)
            self.assertNotIn('list_image_build_capabilities', self.tools)
        self.assertEqual(await self.run_turn('你好', []), [])
        self.assertFalse({'start_instance', 'delete_instance'} & self.tools)
        await self.run_turn('构建开发镜像', ['image_build'])
        self.assertIn('prepare_image_build', self.tools)

    async def test_reference_and_bounded_untrusted_history(self):
        recent = [('user', 'discard-me'), ('user', 'password=private-password'),
                  ('assistant', '实例 test-01 已运行'), ('user', '这个实例的名称是什么？')]

        async def classify(messages):
            payload = json.loads(messages[1].content)
            if payload['question'] == '重启它' and any('test-01' in text for _, text in payload['recent']):
                return response(['instance_write'])
            return response([])

        self.router.side_effect = classify
        self.assertEqual(await self.run_turn('重启它', [], recent=recent), ['instance_write'])
        messages = self.router.call_args.args[0]
        self.assertEqual(len(messages), 2)
        payload = json.loads(messages[1].content)
        self.assertEqual(len(payload['recent']), 4)
        for value in ('private-password', 'private-memory', 'admin'):
            self.assertNotIn(value, str(payload))
        self.assertEqual(set(payload), {'recent', 'question', 'available'})
        self.assertTrue(all(type(v) is bool for v in payload['available'].values()))

    async def test_route_usage_has_separate_generation(self):
        await self.run_turn('查看工作空间', ['readonly'])
        self.assertIsNone(self.finish.call_args.args[6])
        self.assertEqual([call.kwargs['name'] for call in self.trace.start_generation.call_args_list],
                         ['prompt_router', 'model_call'])
        self.trace.start_generation.return_value.update.assert_any_call(usage_details={'input': 8, 'output': 2})
        self.model.bind.assert_called_with(max_tokens=3000, temperature=0, response_format={'type': 'json_object'})
        self.assertNotIn('查看工作空间', str(self.trace.mock_calls))

    async def test_format_retry_and_validation(self):
        rejection = ValueError('response_format not supported')
        rejection.status_code = 400
        msg = response(['monitoring'])
        msg.content = '```json\n' + msg.content + '\n```'
        self.router.side_effect = [rejection, msg]
        with patch.object(settings, 'agent_intent_max_output_tokens', 777):
            self.assertEqual(await self.run_turn('看日志', []), ['monitoring'])
        self.model.bind.assert_called_with(max_tokens=777, temperature=0)
        msg.response_metadata['finish_reason'] = 'length'
        self.assertEqual(intent_router._parse_intent(msg)[1], 'INTENT_TRUNCATED')
        self.router.side_effect = [msg]
        self.assertEqual(await self.run_turn('查看集群概览', []), ['readonly'])

    async def test_malformed_results_and_timeout_fall_back_without_leaking(self):
        for invalid in ('bad-json', '{"domains":["../../private"],"ambiguous":false}',
                        '{"domains":[],"ambiguous":"false"}', '{"domains":[],"ambiguous":false,"path":"x"}'):
            with self.subTest(invalid=invalid), self.assertLogs(intent_router.log) as logs:
                bad = response([])
                bad.content = invalid
                self.router.side_effect = [bad]
                self.assertEqual(await self.run_turn('private-question', []), ['readonly','monitoring','knowledge','platform_maintenance'])
                self.assertIsNone(self.finish.call_args.args[6])
                self.assertNotIn('private', str(logs.output))

        async def hang(messages):
            await asyncio.sleep(1)
        self.router.side_effect = hang
        with patch.object(settings, 'agent_intent_timeout_seconds', 0.01), self.assertLogs(intent_router.log):
            result = await self.run_turn('你好', [], role='user', approval=False)
        self.assertEqual(result, ['readonly', 'monitoring', 'knowledge'])
        self.assertIsNone(self.finish.call_args.args[6])
        self.assertIn('search_knowledge', self.tools)
        self.assertNotIn('prepare_image_build', self.tools)

    async def test_input_budget_including_router(self):
        enc = tiktoken.get_encoding('cl100k_base')

        def tokens(messages):
            return sum(len(enc.encode_ordinary(message.content)) + 8 for message in messages)

        for question, predicted in [
            ('你好，介绍一下你自己', []),
            ('查询我的实例列表', ['readonly']),
            ('某 Pod 为什么一直 Pending', ['readonly', 'monitoring', 'platform_maintenance']),
            ('帮我创建一个 Ubuntu 实例', ['instance_write']),
            ('帮我构建 Ubuntu 24.04 + SSH 镜像', ['image_build']),
            ('总结我上传的面试题.docx', ['knowledge']),
        ]:
            actual = await self.run_turn(question, predicted)
            self.assertEqual(actual, predicted)
            # Compare identical templates, visible schemas, permissions, history and tool evidence.
            before = list(DOMAIN_FILES)
            if self.tools == {'search_knowledge'}:
                before = ['knowledge']
            elif 'search_knowledge' not in self.tools:
                before.remove('knowledge')
            old_messages = list(self.messages)
            suffix = old_messages[0].content[len(load_prompt(actual)[0]):]
            old_messages[0] = old_messages[0].model_copy(update={'content': load_prompt(before)[0] + suffix})
            overhead = len(enc.encode_ordinary(json.dumps(self.schemas, ensure_ascii=False)))
            overhead += sum(len(enc.encode_ordinary(json.dumps(m.tool_calls, ensure_ascii=False)))
                            for m in self.messages if getattr(m, 'tool_calls', None))
            old = tokens(old_messages) + overhead
            main = tokens(self.messages) + overhead
            routing = tokens(self.router.call_args.args[0]) if self.router.called else 0
            print(f'{question} before={old} router={routing} main={main} combined={main + routing}')
            if before == ['knowledge']:
                self.assertEqual(main + routing, old)
            else:
                self.assertLess(main + routing, old)
