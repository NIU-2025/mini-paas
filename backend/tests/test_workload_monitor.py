import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from kubernetes import client

from app.api.auth_dependencies import authenticated_user
from app.api.workload_monitor import TargetVersion, _operate, _target, pod_detail
from app.db.dependencies import get_db
from app.main import app
from app.services import workload_monitor as service
from app.services.monitoring.promql_catalog import admin_pod_queries
from app.services.monitoring.kubernetes_provider import logs
from app.services.operation_service import record_ui_intent


def user(uid, name, *roles):
    return Obj(id=uid, username=name, namespace_name=name, status='active', roles=[Obj(role_code=role) for role in roles])


def instance(i, owner):
    return Obj(id=i, user_id=owner, name=f'instance-{i}', deployment_name=f'mp-{i}', updated_at=datetime(2026, 1, 1),
               creation_status='created', desired_state='running', operation_status='idle')


def labels(uid, iid):
    return {'app.kubernetes.io/managed-by':'mini-paas', 'mini-paas.io/managed-by':'mini-paas',
            'mini-paas.io/user-id':str(uid), 'mini-paas.io/instance-id':str(iid)}


def pod(name, namespace, *, phase='Running', label=None, owner=None, created=None, waiting=None, ready=True):
    container = client.V1Container(name='workload', image='test', resources=client.V1ResourceRequirements())
    state = client.V1ContainerState(waiting=client.V1ContainerStateWaiting(reason=waiting)) if waiting else client.V1ContainerState(running=client.V1ContainerStateRunning())
    status = client.V1ContainerStatus(name='workload', ready=ready, restart_count=0, image='test', image_id='test', state=state)
    return client.V1Pod(metadata=client.V1ObjectMeta(name=name, namespace=namespace, uid=name+'-uid', resource_version='1',
        labels=label or {}, owner_references=[owner] if owner else [], creation_timestamp=created or datetime.now(timezone.utc)),
        spec=client.V1PodSpec(containers=[container]), status=client.V1PodStatus(phase=phase, container_statuses=[status]))


class WorkloadTests(unittest.TestCase):
    def test_pod_detail_includes_storage_without_breaking_basic_detail_on_error(self):
        item = pod('mysql', 'alice')
        row = {'name':'mysql', 'namespace':'alice'}
        claim = {'name':'data', 'bound_verified':True, 'mounts':[{'path':'/var/lib/mysql'}]}
        with patch('app.api.workload_monitor._visible', return_value=(row,item,MagicMock())), \
             patch('app.api.workload_monitor.client.CustomObjectsApi'), \
             patch('app.api.workload_monitor.get_metrics', return_value=([],False)), \
             patch('app.api.workload_monitor.workloads.ensure_same_pod'), \
             patch('app.api.workload_monitor.storage.pod_claims', side_effect=[[claim], RuntimeError('unavailable')]):
            result = pod_detail('alice','mysql','mysql-uid',user(1,'admin','admin'),MagicMock())
            self.assertEqual(result['volumes'], [claim])
            self.assertFalse(result['storage_error'])
            result = pod_detail('alice','mysql','mysql-uid',user(1,'admin','admin'),MagicMock())
            self.assertEqual(result['name'], 'mysql')
            self.assertTrue(result['storage_error'])

    def test_overview_filter_uses_all_categories_and_defaults_to_ten_per_page(self):
        actor = user(1, 'admin', 'admin')
        app.dependency_overrides[authenticated_user] = lambda: actor
        app.dependency_overrides[get_db] = lambda: MagicMock()
        self.addCleanup(app.dependency_overrides.clear)
        rows = [dict(name=f'pod-{i:02}', namespace='system', node_name='node', uid=str(i),
                     owner_name=None, instance_name=None, category='cluster' if i < 8 else 'platform',
                     state='normal' if i < 12 else 'abnormal') for i in range(15)]
        with patch('app.api.workload_monitor.workloads.page_snapshot',
                   return_value=(rows, [], True, 'a1', datetime.now(timezone.utc), True)):
            web = TestClient(app)
            result = web.get('/admin/workload-monitor/pods', params={'category': 'all', 'status': 'normal'})
            self.assertEqual(result.status_code, 200)
            data = result.json()
            self.assertEqual((data['total'], data['counts']['normal'], len(data['items'])), (12, 12, 10))
            self.assertEqual({row['category'] for row in data['items']}, {'cluster', 'platform'})
            all_pods = web.get('/admin/workload-monitor/pods', params={'category': 'all'}).json()
            self.assertEqual((all_pods['total'], all_pods['counts']['total'], len(all_pods['items'])), (15, 15, 10))
        with patch('app.api.workload_monitor.workloads.page_snapshot',
                   return_value=(rows, [], True, 'a1', datetime.now(timezone.utc), False)):
            second = web.get('/admin/workload-monitor/pods', params={'category': 'all', 'page': 2, 'snapshot_id': 'a1'}).json()
            self.assertEqual((second['page'], second['total'], len(second['items'])), (2, 15, 5))
        with patch('app.api.workload_monitor.workloads.page_snapshot',
                   return_value=(rows, [], True, 'b2', datetime.now(timezone.utc), True)):
            refreshed = web.get('/admin/workload-monitor/pods', params={'category': 'all', 'page': 2}).json()
            self.assertEqual((refreshed['page'], len(refreshed['items']), refreshed['snapshot_reset']), (2, 5, False))
            last_page = web.get('/admin/workload-monitor/pods', params={'category': 'all', 'page': 4}).json()
            self.assertEqual((last_page['page'], len(last_page['items']), last_page['page_adjusted']), (2, 5, True))

    def test_status_and_promql_are_bounded(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(service.classify_status(pod('one','alice',phase='Succeeded'))[0], 'completed')
        self.assertEqual(service.classify_status(pod('two','alice',phase='Pending',ready=False,created=now))[0], 'starting')
        self.assertEqual(service.classify_status(pod('three','alice',phase='Pending',ready=False,created=now-timedelta(minutes=5)))[0], 'abnormal')
        self.assertEqual(service.classify_status(pod('four','alice',waiting='CrashLoopBackOff'))[0], 'abnormal')
        queries = admin_pod_queries('alice', 'mp-1-ab-cd')
        self.assertIn('container!="POD"', queries['cpu'][1])
        with self.assertRaises(ValueError):
            admin_pod_queries('alice"} or vector(1)', 'pod')

    @patch('app.services.workload_monitor.get_metrics', return_value=([], False))
    @patch('app.services.workload_monitor.client.BatchV1Api')
    @patch('app.services.workload_monitor.client.CustomObjectsApi')
    @patch('app.services.workload_monitor.make_instance_clients')
    def test_classification_hides_admin_and_preserves_unverified_as_read_only(self, clients, custom, batch, metrics):
        actor, other_admin, ordinary = user(1,'admin','admin'), user(2,'other-admin','admin'), user(3,'alice','user')
        instances = [instance(1,1), instance(2,2), instance(3,3), instance(4,3)]
        rs_ref = client.V1OwnerReference(api_version='apps/v1', kind='ReplicaSet', name='mp-3-rs', uid='rs3', controller=True)
        dep_ref = client.V1OwnerReference(api_version='apps/v1', kind='Deployment', name='mp-3', uid='dep3', controller=True)
        rs = Obj(metadata=client.V1ObjectMeta(name='mp-3-rs', namespace='alice', uid='rs3', owner_references=[dep_ref]))
        deployment = Obj(metadata=client.V1ObjectMeta(name='mp-3', namespace='alice', uid='dep3', labels=labels(3,3)))
        pods = [pod('mp-1-rs-a','admin'), pod('mp-2-rs-a','other-admin'),
                pod('mp-3-rs-a','alice',label=labels(3,3),owner=rs_ref), pod('mp-3-rs-b','alice'),
                pod('dns','kube-system'), pod('backend','niu-service'), pod('misc','other')]
        wrap = lambda items: Obj(items=items, metadata=Obj(_continue=None))
        core, apps = MagicMock(), MagicMock(); clients.return_value = (core, apps)
        core.list_pod_for_all_namespaces.return_value = wrap(pods)
        apps.list_deployment_for_all_namespaces.return_value = wrap([deployment])
        apps.list_replica_set_for_all_namespaces.return_value = wrap([rs])
        batch.return_value.list_job_for_all_namespaces.return_value = wrap([])
        db = MagicMock(); db.scalars.side_effect = [Obj(all=lambda: [actor, other_admin, ordinary]), Obj(all=lambda: instances)]
        rows, missing, available = service.snapshot(db, actor)
        self.assertEqual({row['name'] for row in rows}, {'mp-3-rs-a','mp-3-rs-b','dns','backend','misc'})
        self.assertEqual(next(row for row in rows if row['name']=='mp-3-rs-a')['category'], 'instances')
        self.assertTrue(next(row for row in rows if row['name']=='mp-3-rs-b')['ownership_unverified'])
        self.assertEqual([row['id'] for row in missing], [4])
        self.assertFalse(available)
        self.assertIsNone(rows[0]['cpu_usage_millicores'])

    def test_cross_user_operation_uses_owner_and_distinct_actor(self):
        owner, actor = user(3,'alice','user'), user(1,'admin','admin')
        db = MagicMock(); db.info = {'ui_operation_id':'operation-id'}
        body = TargetVersion(updated_at='2026-01-01T00:00:00')
        with patch('app.api.workload_monitor._target', return_value=(owner, actor)), patch('app.api.workload_monitor._set_lifecycle', return_value={'message':'accepted'}) as lifecycle:
            result = _operate(3, 'stop', body, actor, db)
        self.assertEqual(result['operation_id'], 'operation-id')
        lifecycle.assert_called_once_with(3, 'stop', owner, db, actor=actor)
        db = MagicMock(); db.info = {}
        row = instance(3, 3); row.active_operation_id = None
        record = record_ui_intent(db, owner, row, 'stop', {'instance_id':3}, actor=actor)
        self.assertEqual((record.actor_user_id, record.target_user_id), (1, 3))

    def test_self_and_other_admin_rejected(self):
        actor = user(1,'admin','admin'); db = MagicMock(); db.get.return_value = actor
        body = TargetVersion(updated_at='2026-01-01T00:00:00')
        with patch('app.api.workload_monitor._locked_roles', return_value={'admin'}):
            db.scalar.return_value = 1
            with self.assertRaises(HTTPException) as error:
                _target(db, actor, 1, body)
            self.assertEqual(error.exception.status_code, 404)
            db.scalar.return_value = 2; db.get.side_effect = [actor, user(2,'other','admin')]
            with self.assertRaises(HTTPException) as error:
                _target(db, actor, 2, body)
            self.assertEqual(error.exception.status_code, 404)

    def test_changed_pod_uid_is_rejected_before_mutation(self):
        actor, owner = user(1,'admin','admin'), user(3,'alice','user')
        row = instance(3, 3); row.pvc_name = 'mp-3-workspace'
        db = MagicMock(); db.info = {}; db.get.side_effect = [actor, owner]; db.scalar.return_value = 3
        db.scalars.return_value.first.return_value = row
        body = TargetVersion(updated_at=row.updated_at.isoformat(), pod_uid='old-uid')
        with patch('app.api.workload_monitor._locked_roles', side_effect=[{'admin'}, {'user'}]), \
             patch('app.api.workload_monitor.make_instance_clients', return_value=(MagicMock(), MagicMock())), \
             patch('app.api.workload_monitor.instance_pods', return_value=[]):
            with self.assertRaises(HTTPException) as error:
                _target(db, actor, 3, body)
        self.assertEqual(error.exception.status_code, 409)

    def test_no_pod_target_remains_manageable_and_stale_version_is_rejected(self):
        actor, owner = user(1, 'admin', 'admin'), user(3, 'alice', 'user')
        row = instance(3, 3)
        db = MagicMock(); db.info = {}; db.get.side_effect = [actor, owner, actor, owner]
        db.scalar.return_value = 3; db.scalars.return_value.first.return_value = row
        with patch('app.api.workload_monitor._locked_roles', side_effect=[{'admin'}, {'user'}, {'admin'}, {'user'}]):
            target = _target(db, actor, 3, TargetVersion(updated_at=row.updated_at.isoformat()))
            self.assertEqual(target, (owner, actor))
            with self.assertRaises(HTTPException) as error:
                _target(db, actor, 3, TargetVersion(updated_at='stale'))
        self.assertEqual(error.exception.status_code, 409)

    def test_snapshot_pagination_must_progress(self):
        method = MagicMock(return_value=Obj(items=[], metadata=Obj(_continue='same')))
        with self.assertRaises(RuntimeError):
            service._all(method)

    def test_snapshot_is_bound_to_actor_and_authorization(self):
        service._cache.clear()
        self.addCleanup(service._cache.clear)
        actor = user(1,'admin','admin')
        with patch.object(service, 'authority_fingerprint', side_effect=['v1','v1','v1','v2','v2']), \
             patch.object(service, 'snapshot', side_effect=[([{'name':'a'}], [], True), ([{'name':'b'}], [], False)]) as take:
            first = service.page_snapshot(MagicMock(), actor)
            cached = service.page_snapshot(MagicMock(), actor, first[3])
            changed = service.page_snapshot(MagicMock(), actor, first[3])
        self.assertEqual(first[3], cached[3])
        self.assertNotEqual(first[3], changed[3])
        self.assertEqual(take.call_count, 2)

    def test_init_container_logs_are_bounded_and_redacted(self):
        item = pod('one','alice')
        item.spec.init_containers = [client.V1Container(name='init', image='test')]
        core = MagicMock(); core.read_namespaced_pod_log.return_value = 'password=example-secret'
        result = logs(core, item, 'init', 100)
        self.assertNotIn('example-secret', result['logs'])
        self.assertEqual(core.read_namespaced_pod_log.call_args.kwargs['limit_bytes'], 65536)

    def test_non_admin_cannot_use_any_new_route(self):
        app.dependency_overrides[authenticated_user] = lambda: user(3,'alice','user')
        app.dependency_overrides[get_db] = lambda: MagicMock()
        self.addCleanup(app.dependency_overrides.clear)
        web = TestClient(app)
        for method, path in [('get','/pods'), ('get','/pods/alice/a?uid=uid'), ('get','/pods/alice/a/logs?uid=uid&container=workload'),
                             ('get','/pods/alice/a/events?uid=uid'), ('get','/pods/alice/a/metrics?uid=uid'), ('get','/operations/x')]:
            self.assertEqual(getattr(web, method)('/admin/workload-monitor'+path).status_code, 403)
        for method, path in [('post','/instances/1/stop'), ('post','/instances/1/restart'), ('delete','/instances/1')]:
            self.assertEqual(web.request(method, '/admin/workload-monitor'+path, json={'updated_at':'x','confirmation_name':'x'} if method == 'delete' else {'updated_at':'x'}).status_code, 403)
