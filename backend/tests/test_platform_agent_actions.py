from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from app.agent.tools.platform import build_registry
from app.agent.tools.selection import select_tools
from app.schemas.platform_action import Image, Resources, DeletePod, Scale, Schedule, Suspend, WRITES
from app.services import platform_operations as ops


class PlatformActionTests(unittest.TestCase):
    def setUp(self):
        self.target = dict(kind='Deployment', name='backend', namespace='niu-service')
        self.doc = dict(metadata=dict(uid='old',resourceVersion='rv'),
            spec=dict(replicas=2,template=dict(spec=dict(containers=[
                dict(name='sidecar', image='repo:1'),
                dict(name='main', image='repo:1', env=[dict(name='unchanged')], resources=dict(limits=dict(cpu='1')))]))))

    def test_permissions_and_budget(self):
        registry = build_registry(enable_writes=True)
        self.assertFalse(set(WRITES).intersection(t.name for t in registry.visible({'user'})))
        for question, name in [('把 backend 的镜像换成 repo:2','prepare_controller_image_update'),
                ('删除异常 backend Pod','prepare_abnormal_platform_pod_delete'),
                ('将 backend CPU 改成 200m','prepare_controller_resource_update'),
                ('暂停知识库快照','prepare_cronjob_suspend_update')]:
            tools,_ = select_tools(registry.visible({'admin'}),{'admin'},question,('readonly',))
            names = {t.name for t in tools}
            self.assertIn(name,names)
            self.assertIn('get_workload_pod_detail' if 'Pod' in question else 'get_platform_controller_detail',names)
            self.assertFalse(any(t.internal for t in tools))

    def test_image_patch_guards_target_and_changes_one_leaf(self):
        old = deepcopy(self.doc)
        args = Image(**self.target,container_name='main',image='DESKTOP-12UBIUV:5000/mini-paas/backend:v2')
        expected, patch_ops, changes = ops.build_patch(self.doc,args)
        self.assertEqual(self.doc,old)
        self.assertEqual([x['value'] for x in patch_ops[:3]],['old','rv','main'])
        self.assertEqual([x['path'] for x in changes],['/spec/template/spec/containers/1/image'])
        old['spec']['template']['spec']['containers'][1]['image'] = args.image
        self.assertEqual(expected,old['spec'])
        self.assertFalse(ops.build_patch(old,args)[2])
        for image in ('https://x:y@host/repo','repo;echo','repo:1\n','host:70000/a'):
            with self.assertRaises(ValueError):
                Image(**self.target,container_name='main',image=image)

    def test_resources_preserve_limits(self):
        args = Resources(**self.target,container_name='main',requests_cpu_m=200)
        spec,changes,_ = ops.build_patch(self.doc,args)
        self.assertEqual(spec['template']['spec']['containers'][1]['resources'],
                         {'limits':{'cpu':'1'},'requests':{'cpu':'200m'}})
        self.assertEqual(changes[-1]['path'],'/spec/template/spec/containers/1/resources/requests/cpu')
        with self.assertRaises(ValueError):
            ops.build_patch(self.doc,Resources(**self.target,container_name='main',requests_cpu_m=1001))

    def test_scale_schedule_suspend(self):
        self.assertEqual(ops.build_patch(self.doc,Scale(**self.target,replicas=0))[1][-1]['value'],0)
        for v in (-1,True,1.5):
            with self.assertRaises(ValueError):
                Scale(**self.target,replicas=v)
        target = {**self.target,'kind':'CronJob'}
        for bad in ('TZ=UTC * * * * *','60 1 * * *','0 0 1 13 *'):
            with self.assertRaises(ValueError):
                Schedule(**target,schedule=bad)
        self.doc['spec'] = dict(timeZone='Asia/Shanghai',schedule='0 1 * * *',suspend=False)
        for args in (Schedule(**target,schedule='0 2 * * *'), Suspend(**target,suspend=True)):
            spec,_,diff = ops.build_patch(self.doc,args)
            self.assertEqual(spec['timeZone'],'Asia/Shanghai')
            self.assertEqual(len(diff),1)

    def test_stale_observation_blocks_dry_run(self):
        args = Scale(**self.target,replicas=1)
        user = NS(status='active',roles=[NS(role_code='admin')])
        with patch.object(ops,'namespace_allowed',return_value=True), patch.object(ops.ctl,'read',
                return_value=NS(metadata=NS(uid='new'))), patch.object(ops.ctl,'patch_controller') as mutate:
            with self.assertRaises(ops.InvalidChange):
                ops.preflight(Mock(),user,args,dict(self.target,uid='old',resource_version='rv'))
            mutate.assert_not_called()

    def test_replacement_pod_is_never_deleted_by_observation(self):
        args = DeletePod(kind='Pod',namespace='niu-service',name='backend-a',uid='old')
        core = Mock()
        core.read_namespaced_pod.return_value.metadata.uid='new'
        with patch.object(ops,'namespace_allowed',return_value=True), patch.object(ops.workloads,
                'make_instance_clients',return_value=(core,None)):
            self.assertEqual(ops.observe(Mock(),args,{},dict(request='unknown'))[0],'completed')
            core.delete_namespaced_pod.assert_not_called()
