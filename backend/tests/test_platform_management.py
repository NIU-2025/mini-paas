import unittest
import json
from datetime import datetime, timezone
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch

import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient
from kubernetes import client
from app.api.auth_dependencies import authenticated_user
from app.api.workload_monitor import delete_platform_pod
from app.api.platform_management import Edit, validate_edit, associate_owners, check_token, check_controller, save_controller
from app.db.dependencies import get_db
from app.main import app
from app.services import platform_controllers as ctl, workload_storage as storage


def deployment():
    return client.V1Deployment(api_version='apps/v1', kind='Deployment',
        metadata=client.V1ObjectMeta(name='backend',namespace='niu-service',uid='uid1',resource_version='5'),
        spec=client.V1DeploymentSpec(replicas=1,selector=client.V1LabelSelector(match_labels={'app':'backend'}),
            template=client.V1PodTemplateSpec(metadata=client.V1ObjectMeta(labels={'app':'backend'}),
                spec=client.V1PodSpec(containers=[client.V1Container(name='backend',image='example:v1')]))))


class PlatformManagementTests(unittest.TestCase):
    def test_semantic_diff_nests_named_container_and_keeps_annotation_distinct(self):
        before = ctl.editable_document(deployment(), 'Deployment')
        before['metadata']['annotations'] = {'kubectl.kubernetes.io/last-applied-configuration': '{"image":"v1"}'}
        after = json.loads(json.dumps(before))
        after['spec']['template']['spec']['containers'][0]['image'] = 'example:v2'
        diff = ctl.semantic_changes(before, after)
        self.assertEqual(len(diff), 1)
        self.assertEqual(diff[0]['path'], '/spec/template/spec/containers/0/image')
        self.assertEqual((diff[0]['before'], diff[0]['after']), ('example:v1', 'example:v2'))
        self.assertIn('backend', diff[0]['label'])
        after['metadata']['annotations']['kubectl.kubernetes.io/last-applied-configuration'] = '{"image":"v2"}'
        self.assertEqual(len(ctl.semantic_changes(before, after)), 2)
        after['spec']['template']['spec']['containers'][0]['image'] = 'example:v1'
        only = ctl.semantic_changes(before, after)
        self.assertEqual(len(only), 1)
        self.assertTrue(only[0]['path'].startswith('/metadata/annotations/'))

    def test_semantic_diff_handles_order_missing_types_and_escaped_keys(self):
        before = {'spec': {'containers': [{'name':'a','image':'one'}, {'name':'b','image':'two'}],
                           'a/b~c': None, 'value': True}, 'metadata': {}}
        after = {'spec': {'containers': [{'name':'b','image':'two'}, {'name':'a','image':'new'}],
                          'added': None, 'value': 1}, 'metadata': {}}
        diff = ctl.semantic_changes(before, after)
        self.assertTrue(any(d['type'] == 'order' for d in diff))
        self.assertTrue(any(d['path'] == '/spec/containers/0/image' for d in diff))
        moved = next(d for d in diff if d['path'] == '/spec/containers/0/image')
        self.assertEqual(moved['after_path'], '/spec/containers/1/image')
        self.assertTrue(any(d['path'] == '/spec/a~1b~0c' and d['type'] == 'remove' for d in diff))
        self.assertTrue(any(d['path'] == '/spec/added' and not d['before_present'] and d['after_present'] for d in diff))
        self.assertTrue(any(d['path'] == '/spec/value' for d in diff))
        self.assertTrue(ctl.changes([True], [1]))

    def test_ambiguous_array_is_whole_and_duplicate_yaml_is_rejected(self):
        before = {'spec': {'containers': [{'name':'a','x':1},{'name':'a','x':2}]}}
        after = {'spec': {'containers': [{'name':'a','x':3},{'name':'a','x':2}]}}
        diff = ctl.semantic_changes(before, after)
        self.assertEqual((len(diff), diff[0]['path'], diff[0]['before']), (1, '/spec/containers', before['spec']['containers']))
        with self.assertRaises(ValueError): ctl.parse_yaml('x: 1\nx: 2')
        self.assertEqual(ctl.semantic_changes({'spec': {'a': 1, 'b': 'x'}},
                                              {'spec': {'b': 'x', 'a': 1}}), [])

    def test_save_requires_token_bound_to_exact_yaml_and_target(self):
        body = Edit(uid='uid1', resource_version='5', yaml='spec: {}')
        with patch.object(ctl.settings, 'jwt_secret_key', 'k' * 32):
            token = check_token('Deployment', 'niu-service', 'backend', body)
            self.assertEqual(len(token), 64)
            self.assertNotEqual(token, check_token('Deployment', 'niu-service', 'other', body))
            body.yaml += '\n# edit'
            body.check_token = token
            with patch('app.api.platform_management.audit') as audit, \
                 patch('app.api.platform_management.finish') as finish, \
                 patch.object(ctl, 'patch_controller') as send:
                with self.assertRaises(HTTPException) as error:
                    save_controller('Deployment', 'niu-service', 'backend', body, Obj(id=1), MagicMock())
                self.assertEqual(error.exception.status_code, 409)
                audit.assert_called_once()
                self.assertEqual(finish.call_args.args[2:], ('blocked', 'CHECK_TOKEN_INVALID'))
                send.assert_not_called()

    def test_check_preview_uses_dry_run_baseline_and_fails_on_conflict(self):
        obj = deployment()
        baseline = ctl.editable_document(obj, 'Deployment')
        changed = json.loads(json.dumps(baseline))
        changed['spec']['template']['spec']['containers'][0]['image'] = 'example:v2'
        body = Edit(uid='uid1', resource_version='5', yaml=yaml.safe_dump(changed))
        with patch.object(ctl.settings, 'jwt_secret_key', 'k' * 32), \
             patch.object(ctl, 'read', return_value=obj), \
             patch.object(ctl, 'raw_document', return_value=baseline), \
             patch.object(ctl, 'patch_controller') as send:
            result = check_controller('Deployment', 'niu-service', 'backend', body, Obj(id=1), MagicMock())
            self.assertTrue(send.call_args.args[-1])
            self.assertEqual(result['changes'][0]['path'], '/spec/template/spec/containers/0/image')
            self.assertEqual(yaml.safe_load(result['before_yaml']), baseline)
            self.assertEqual(result['check_token'], check_token('Deployment', 'niu-service', 'backend', body))
            body.resource_version = '4'
            with self.assertRaises(HTTPException) as error:
                check_controller('Deployment', 'niu-service', 'backend', body, Obj(id=1), MagicMock())
            self.assertEqual(error.exception.status_code, 409)
    def test_yaml_identity_version_and_minimal_patch(self):
        obj = deployment(); doc=ctl.editable_document(obj,'Deployment')
        doc['spec']['replicas']=2
        patch_ops, paths=ctl.prepare(obj,'Deployment','niu-service','backend','uid1','5',yaml.safe_dump(doc))
        self.assertEqual(paths,['/spec/replicas'])
        self.assertEqual(patch_ops[-1], {'op':'replace','path':'/spec/replicas','value':2})
        self.assertEqual(ctl.prepare(obj,'Deployment','niu-service','backend','uid1','5',yaml.safe_dump(ctl.editable_document(obj,'Deployment')))[1], [])
        doc['metadata']['labels']={'team':'platform'}
        self.assertIn('/metadata/labels',ctl.prepare(obj,'Deployment','niu-service','backend','uid1','5',yaml.safe_dump(doc))[1])
        with self.assertRaises(RuntimeError): ctl.prepare(obj,'Deployment','niu-service','backend','uid1','4',yaml.safe_dump(doc))
        doc['metadata']['name']='other'
        with self.assertRaises(ValueError): ctl.prepare(obj,'Deployment','niu-service','backend','uid1','5',yaml.safe_dump(doc))
        for invalid in ['a: 1\n---\nb: 2', 'a: [', 'a: &x [*x]', 'a: '+('x'*ctl.MAX_YAML)]:
            with self.assertRaises(ValueError): ctl.parse_yaml(invalid)

    def test_allowlist_and_terminal_job(self):
        db=MagicMock(); db.scalar.return_value=None
        self.assertTrue(ctl.permitted(db,'Deployment','niu-service','backend'))
        self.assertFalse(ctl.permitted(db,'Deployment','kube-system','backend'))
        self.assertFalse(ctl.permitted(db,'Deployment','niu-service','random'))
        db.scalar.return_value=3
        self.assertFalse(ctl.permitted(db,'Deployment','niu-service','backend'))
        self.assertTrue(ctl.terminal(Obj(status=Obj(conditions=[Obj(type='Failed',status='True')]))))

    def test_raw_controller_preserves_unknown_fields(self):
        obj=deployment(); raw=ctl.editable_document(obj,'Deployment')
        raw['spec']['template']['spec']['futureField']={'feature':True}
        response=MagicMock(); response.read.return_value=json.dumps(raw).encode()
        api=MagicMock(); api.read_namespaced_deployment.return_value=response
        with patch.object(ctl,'api',return_value=(api,'deployment')):
            baseline=ctl.raw_document('Deployment','niu-service','backend',obj)
        self.assertEqual(baseline['spec']['template']['spec']['futureField'],{'feature':True})
        self.assertFalse(api.read_namespaced_deployment.call_args.kwargs['_preload_content'])
        changed=ctl.parse_yaml(yaml.safe_dump(baseline)); changed['spec']['replicas']=3
        _, paths=ctl.prepare(obj,'Deployment','niu-service','backend','uid1','5',yaml.safe_dump(changed),baseline)
        self.assertEqual(paths,['/spec/replicas'])

    def test_dry_run_failure_never_commits_patch(self):
        obj=deployment(); doc=ctl.editable_document(obj,'Deployment'); doc['spec']['replicas']=2
        body=Edit(uid='uid1',resource_version='5',yaml=yaml.safe_dump(doc))
        with patch.object(ctl,'read',return_value=obj), patch.object(ctl,'raw_document',return_value=ctl.editable_document(obj,'Deployment')), patch.object(ctl,'patch_controller',side_effect=ValueError('invalid')) as send:
            with self.assertRaises(ValueError): validate_edit('Deployment','niu-service','backend',body,MagicMock())
            self.assertTrue(send.call_args.args[-1])
            self.assertEqual(send.call_count,1)

    def test_delete_requires_platform_abnormal_and_uid_precondition(self):
        actor=Obj(id=1,username='admin'); db=MagicMock()
        pod=client.V1Pod(metadata=client.V1ObjectMeta(name='bad',namespace='niu-service',uid='u1',resource_version='7'),
                         spec=client.V1PodSpec(containers=[client.V1Container(name='x')]), status=client.V1PodStatus(phase='Failed'))
        core=MagicMock(); row={'category':'platform','state':'abnormal','controller':{'kind':'Deployment','name':'backend'}}
        with patch('app.api.workload_monitor._visible',return_value=(row,pod,core)), patch('app.api.workload_monitor.kube.read_pod',return_value=pod), \
             patch('app.api.workload_monitor.audit',side_effect=lambda *a, **k: Obj(operation_id='op',request_payload={})), patch('app.api.workload_monitor.finish'):
            self.assertEqual(delete_platform_pod('niu-service','bad','u1',actor,db)['status'],'accepted')
            options=core.delete_namespaced_pod.call_args.kwargs['body']
            self.assertEqual((options.preconditions.uid,options.preconditions.resource_version),('u1','7'))
            row['state']='normal'
            with self.assertRaises(HTTPException): delete_platform_pod('niu-service','bad','u1',actor,db)
            self.assertEqual(core.delete_namespaced_pod.call_count,1)

    def test_storage_does_not_scan_unbound_or_invent_usage(self):
        storage._cache.clear(); storage._attempts.clear()
        self.addCleanup(storage._cache.clear); self.addCleanup(storage._attempts.clear)
        core=MagicMock(); core.read_namespaced_persistent_volume_claim.return_value=Obj(metadata=Obj(uid='u'),status=Obj(phase='Pending'),spec=Obj(volume_name=None))
        with patch.object(storage,'make_instance_clients',return_value=(core,MagicMock())), patch.object(storage,'volume_metrics') as metrics:
            self.assertEqual(storage.scan('admin','data','u')['status'], 'unavailable')
            self.assertEqual(core.read_namespaced_persistent_volume_claim.call_count, 2)
            metrics.assert_not_called()
        self.assertIsNone(storage.cached('admin','unknown','none'))

    def test_storage_retries_once_then_caches_failure_until_expiry(self):
        storage._cache.clear(); storage._attempts.clear()
        self.addCleanup(storage._cache.clear); self.addCleanup(storage._attempts.clear)
        good={'status':'available','source':'卷指标','used_bytes':42,'capacity_bytes':100}
        with patch.object(storage,'monotonic',return_value=100), \
             patch.object(storage,'_scan_once',side_effect=[ValueError('runtime secret'),good]) as attempt:
            self.assertEqual(storage.scan('ns','success','uid'),good)
            self.assertEqual(attempt.call_count,2)
        with patch.object(storage,'monotonic',return_value=100), \
             patch.object(storage,'_scan_once',side_effect=ValueError('runtime secret')) as attempt:
            result=storage.scan('ns','failed','uid')
            self.assertEqual(result['status'],'unavailable')
            self.assertNotIn('runtime secret',str(result))
            self.assertEqual(storage.scan('ns','failed','uid')['status'],'unavailable')
            self.assertEqual(attempt.call_count,2)
        with patch.object(storage,'monotonic',return_value=100+storage.settings.workload_storage_cache_seconds+1), \
             patch.object(storage,'_scan_once',return_value=good) as attempt:
            self.assertEqual(storage.scan('ns','failed','uid'),good)
            self.assertEqual(attempt.call_count,1)

    def test_pod_claims_include_real_mount_and_only_verified_binding(self):
        mount = client.V1VolumeMount(name='data', mount_path='/var/lib/mysql')
        pod = client.V1Pod(metadata=client.V1ObjectMeta(name='mysql', namespace='ns'),
            spec=client.V1PodSpec(containers=[client.V1Container(name='mysql', image='mysql', volume_mounts=[mount])],
                volumes=[client.V1Volume(name='data',persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name='mysql-data'))]))
        claim = Obj(metadata=Obj(uid='claim-uid'), status=Obj(phase='Bound',capacity={'storage':'10Gi'}),
                    spec=Obj(volume_name='pv1',resources=Obj(requests={'storage':'10Gi'})))
        volume = Obj(metadata=Obj(uid='pv-uid'), spec=Obj(claim_ref=Obj(uid='claim-uid', namespace='ns', name='mysql-data')))
        core=MagicMock(); core.read_namespaced_persistent_volume_claim.return_value=claim; core.read_persistent_volume.return_value=volume
        with patch.object(storage,'cached',return_value=None): result=storage.pod_claims(core,pod)
        self.assertEqual(result[0]['mounts'][0]['path'],'/var/lib/mysql')
        self.assertEqual(result[0]['request_bytes'],10 * 1024**3)
        self.assertTrue(result[0]['bound_verified'])
        volume.spec.claim_ref.uid='another-claim'
        self.assertFalse(storage.pod_claims(core,pod)[0]['bound_verified'])

    def test_pv_inventory_exposes_only_verified_claim_for_automatic_sampling(self):
        claim=Obj(metadata=Obj(namespace='ns',name='data',uid='u',labels={},creation_timestamp=None),
            status=Obj(phase='Bound',capacity={'storage':'1Gi'}),
            spec=Obj(volume_name='pv1',resources=Obj(requests={'storage':'1Gi'}),storage_class_name='local',access_modes=['ReadWriteOnce']))
        volume=Obj(metadata=Obj(name='pv1',uid='v',creation_timestamp=None),status=Obj(phase='Bound'),
            spec=Obj(claim_ref=Obj(uid='u',namespace='ns',name='data'),capacity={'storage':'1Gi'},storage_class_name='local',
                     persistent_volume_reclaim_policy='Retain',access_modes=['ReadWriteOnce'],node_affinity=None))
        core=MagicMock();wrap=lambda items:Obj(items=items,metadata=Obj(_continue=None))
        core.list_persistent_volume_claim_for_all_namespaces.return_value=wrap([claim])
        core.list_persistent_volume.return_value=wrap([volume]);core.list_pod_for_all_namespaces.return_value=wrap([])
        with patch.object(storage,'make_instance_clients',return_value=(core,MagicMock())), patch.object(storage,'cached',return_value=None):
            _,_,pvs,_=storage.inventory()
        self.assertEqual(pvs[0]['claim_uid'],'u')
        self.assertIsNone(pvs[0]['usage'])
        with patch.object(storage,'make_instance_clients',return_value=(core,MagicMock())), patch.object(storage,'cached',return_value={'status':'unavailable','retry_after_seconds':120}):
            _,claims,pvs,_=storage.inventory()
        self.assertEqual((claims[0]['sample_status'],pvs[0]['sample_status']),('unavailable','unavailable'))
        self.assertIsNone(claims[0]['usage']); self.assertIsNone(pvs[0]['usage'])

    def test_storage_owner_requires_matching_verified_labels(self):
        user=Obj(id=1,username='admin',namespace_name='admin-ns')
        instance=Obj(id=10,name='mine',pvc_name='pvc-10')
        labels={'app.kubernetes.io/managed-by':'mini-paas','mini-paas.io/managed-by':'mini-paas',
                'mini-paas.io/user-id':'1','mini-paas.io/instance-id':'10'}
        claims=[{'namespace':'admin-ns','name':'pvc-10','bound_verified':True,'pv_name':'pv1','_ownership_labels':labels},
                {'namespace':'admin-ns','name':'forged','bound_verified':False,'pv_name':None,'_ownership_labels':{}}]
        volumes=[{'name':'pv1','claim_namespace':'admin-ns','claim_name':'pvc-10'}]
        db=MagicMock();db.execute.return_value.all.return_value=[(instance,user)]
        associate_owners(db,claims,volumes)
        self.assertEqual((claims[0]['owner_id'],volumes[0]['instance_id']),(1,10))
        self.assertNotIn('owner_id',claims[1])

    def test_volume_metrics_reject_stale_and_conflicting_values(self):
        now=datetime.now(timezone.utc).timestamp()
        def vector(values): return ({'resultType':'vector','result':[{'metric':{'namespace':'ns','persistentvolumeclaim':'data','instance':key},'value':[now,str(value)]} for key,value in values]},False,None)
        samples=[vector([('node',40)]),vector([('node',now)]),vector([('node',100)]),vector([('node',now)])]
        with patch.object(storage.prom,'_get',side_effect=samples):
            self.assertEqual(storage.volume_metrics('ns','data')['used_bytes'],40)
        stale=[vector([('node',40)]),vector([('node',now-600)]),vector([('node',100)]),vector([('node',now)])]
        with patch.object(storage.prom,'_get',side_effect=stale): self.assertIsNone(storage.volume_metrics('ns','data'))

    def test_scan_uses_fixed_command_and_path_as_one_argument(self):
        storage._cache.clear(); storage._attempts.clear()
        volume=client.V1Volume(name='data',persistent_volume_claim=client.V1PersistentVolumeClaimVolumeSource(claim_name='data'))
        container=client.V1Container(name='db',image='db',volume_mounts=[client.V1VolumeMount(name='data',mount_path='/data with space')])
        status=client.V1ContainerStatus(name='db',image='db',image_id='db',ready=True,restart_count=0,state=client.V1ContainerState(running=client.V1ContainerStateRunning()))
        pod=client.V1Pod(metadata=client.V1ObjectMeta(name='db',namespace='ns',uid='p',resource_version='1'),spec=client.V1PodSpec(containers=[container],volumes=[volume]),status=client.V1PodStatus(phase='Running',container_statuses=[status]))
        core=MagicMock();core.read_namespaced_pod.return_value=pod
        core.read_namespaced_persistent_volume_claim.return_value=Obj(metadata=Obj(uid='u',creation_timestamp=datetime.now(timezone.utc)),status=Obj(phase='Bound'),spec=Obj(volume_name='pv1',resources=Obj(requests={'storage':'1000'})))
        core.read_persistent_volume.return_value=Obj(metadata=Obj(uid='pv-uid'),spec=Obj(claim_ref=Obj(uid='u',namespace='ns',name='data')))
        core.list_namespaced_pod.return_value=Obj(items=[pod],metadata=Obj(_continue=None))
        ws=MagicMock();ws.is_open.side_effect=[True,False,False];ws.peek_stdout.return_value=True;ws.read_stdout.return_value='42\t/data with space\n';ws.peek_stderr.return_value=False;ws.returncode=0
        with patch.object(storage,'make_instance_clients',return_value=(core,MagicMock())), patch.object(storage,'volume_metrics',return_value=None), patch.object(storage,'stream',return_value=ws) as execute:
            result=storage.scan('ns','data','u')
        self.assertEqual((result['source'],result['used_bytes']),('挂载目录估算',42))
        self.assertEqual(execute.call_args.kwargs['command'][-1],'/data with space')
        self.assertEqual(execute.call_args.kwargs['command'][:3],['timeout','-k','2'])
        storage._cache.clear(); storage._attempts.clear()

    def test_non_admin_denied_new_routes(self):
        app.dependency_overrides[authenticated_user]=lambda: Obj(id=2,username='user',status='active',roles=[Obj(role_code='user')])
        app.dependency_overrides[get_db]=lambda: MagicMock()
        self.addCleanup(app.dependency_overrides.clear)
        web=TestClient(app)
        for path in ('/admin/platform/controllers','/admin/platform/storage/pvc','/admin/platform/storage/pv',
                     '/admin/platform/controllers/Deployment/niu-service/backend'):
            self.assertEqual(web.get(path).status_code,403)
        self.assertEqual(web.delete('/admin/workload-monitor/pods/niu-service/bad?uid=u').status_code,403)
