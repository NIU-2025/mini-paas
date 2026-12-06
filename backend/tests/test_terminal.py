import unittest
import time
import threading
from datetime import datetime, timezone
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from app.main import app
from types import SimpleNamespace as Obj
from unittest.mock import MagicMock, patch


class TerminalAuthTests(unittest.TestCase):
    def test_first_message_must_be_auth(self):
        with TestClient(app).websocket_connect('/ws/instances/1/terminal') as ws:
            ws.send_json({'type': 'input', 'data': 'whoami'})
            with self.assertRaises(WebSocketDisconnect) as error:
                ws.receive_json()
            self.assertEqual(error.exception.code, 4401)

    def test_invalid_token_is_rejected(self):
        with TestClient(app).websocket_connect('/ws/instances/1/terminal') as ws:
            ws.send_json({'type': 'auth', 'token': 'invalid'})
            with self.assertRaises(WebSocketDisconnect) as error:
                ws.receive_json()
            self.assertEqual(error.exception.code, 4401)

    @patch('app.api.terminal.AUTH_TIMEOUT', 0.02)
    def test_missing_auth_times_out(self):
        with TestClient(app).websocket_connect('/ws/instances/1/terminal') as ws:
            with self.assertRaises(WebSocketDisconnect) as error:
                ws.receive_json()
            self.assertEqual(error.exception.code, 4401)

    def test_client_cannot_choose_exec_target(self):
        from app.api.terminal import valid_message
        self.assertFalse(valid_message({'type': 'input', 'data': 'ls', 'namespace': 'other'}))
        self.assertFalse(valid_message({'type': 'resize', 'cols': True, 'rows': 30}))
        self.assertTrue(valid_message({'type': 'input', 'data': '\x03'}))
        self.assertTrue(valid_message({'type': 'resize', 'cols': 80, 'rows': 24}))

    @patch('app.services.namespace_service.client.RbacAuthorizationV1Api')
    def test_wrong_rolebinding_must_not_be_overwritten(self, api):
        from app.services.namespace_service import provision_exec_rolebinding
        api.return_value.read_namespaced_role_binding.return_value = Obj(
            role_ref=Obj(api_group='rbac.authorization.k8s.io', kind='ClusterRole', name='wrong'), subjects=[])
        with self.assertRaises(ValueError):
            provision_exec_rolebinding('alice')
        api.return_value.patch_namespaced_role_binding.assert_not_called()

    @patch('app.services.namespace_service.client.RbacAuthorizationV1Api')
    def test_rolebinding_creation_is_namespaced_and_limited(self, api):
        from kubernetes.client.exceptions import ApiException
        from app.services.namespace_service import provision_exec_rolebinding
        api.return_value.read_namespaced_role_binding.side_effect = ApiException(status=404)
        provision_exec_rolebinding('alice')
        args = api.return_value.create_namespaced_role_binding.call_args.args
        self.assertEqual(args[0], 'alice')
        self.assertEqual((args[1].role_ref.kind, args[1].role_ref.name), ('ClusterRole', 'mini-paas-user-pod-exec'))
        self.assertEqual((args[1].subjects[0].name, args[1].subjects[0].namespace), ('mini-paas-backend', 'niu-service'))

    @patch('app.api.terminal.make_clients')
    @patch('app.api.terminal.decode_access_token', return_value={'exp': 4102444800})
    @patch('app.api.auth_dependencies.decode_access_token', return_value={'sub': '1', 'ver': 0})
    @patch('app.api.terminal.SessionLocal')
    def test_disabled_unverified_and_revoked_users_cannot_connect(self, session, decode, claims, clients):
        from fastapi import HTTPException
        from app.api.terminal import resolve_terminal
        db = session.return_value.__enter__.return_value
        for user in [Obj(status='disabled', email_verified_at=datetime.now(), token_version=0),
                     Obj(status='active', email_verified_at=None, token_version=0),
                     Obj(status='active', email_verified_at=datetime.now(), token_version=1)]:
            db.get.return_value = user
            with self.subTest(user=user), self.assertRaises(HTTPException):
                resolve_terminal('token', 9)
        clients.assert_not_called()

    @patch('app.api.terminal.make_clients')
    @patch('app.api.terminal.decode_access_token', return_value={'exp': 4102444800})
    @patch('app.api.auth_dependencies.decode_access_token', return_value={'sub': '1', 'ver': 0})
    @patch('app.api.terminal.SessionLocal')
    def test_target_is_chosen_from_owned_ready_pod(self, session, decode, claims, clients):
        from app.api.terminal import resolve_terminal
        db = session.return_value.__enter__.return_value
        db.get.return_value = Obj(id=1, namespace_name='alice', namespace_status='ready', status='active', email_verified_at=datetime.now(), token_version=0)
        db.scalars.return_value.first.return_value = Obj(id=9, user_id=1, creation_status='created', desired_state='running', operation_status='idle')
        labels = {'app.kubernetes.io/managed-by': 'mini-paas', 'mini-paas.io/managed-by': 'mini-paas', 'mini-paas.io/user-id': '1', 'mini-paas.io/instance-id': '9'}
        pod = Obj(metadata=Obj(name='pod-9', uid='uid', labels=labels, creation_timestamp=datetime.now(timezone.utc), deletion_timestamp=None),
                  status=Obj(phase='Running', conditions=[Obj(type='Ready', status='True')]), spec=Obj(containers=[Obj(name='workload')]))
        core = MagicMock(); clients.return_value = core, MagicMock()
        core.list_namespaced_pod.return_value.items = [pod]
        core.read_namespaced_pod.return_value = pod
        _, namespace, name, _, _ = resolve_terminal('token', 9)
        self.assertEqual((namespace, name), ('alice', 'pod-9'))
        self.assertIn('instances.user_id', str(db.scalars.call_args.args[0]))
        session.return_value.__exit__.assert_called_once()
        core.read_namespaced_pod.return_value = Obj(metadata=Obj(name='pod-9', uid='other', labels=labels), status=pod.status, spec=pod.spec)
        with self.assertRaises(Exception):
            resolve_terminal('token', 9)

    @patch('app.api.terminal.stream')
    @patch('app.api.terminal.resolve_terminal')
    def test_disconnect_closes_exec_and_command_is_fixed(self, resolve, stream):
        closed = threading.Event()
        remote = MagicMock()
        remote.is_open.return_value = True
        remote.update.side_effect = lambda **kwargs: time.sleep(0.01)
        remote.peek_channel.return_value = False
        remote.close.side_effect = closed.set
        stream.return_value = remote
        resolve.return_value = MagicMock(), 'alice', 'pod-9', time.time() + 30, False
        with TestClient(app).websocket_connect('/ws/instances/9/terminal') as ws:
            ws.send_json({'type': 'auth', 'token': 'token'})
            self.assertEqual(ws.receive_json()['type'], 'ready')
            ws.send_json({'type': 'input', 'data': '\x03'})
            ws.send_json({'type': 'resize', 'cols': 120, 'rows': 30})
            for _ in range(100):
                if remote.write_stdin.called and remote.write_channel.called:
                    break
                time.sleep(0.01)
            remote.write_stdin.assert_called_with('\x03')
            import json
            channel, data = remote.write_channel.call_args.args
            self.assertEqual(channel, 4)
            self.assertEqual(json.loads(data), {'Width': 120, 'Height': 30})
        self.assertTrue(closed.wait(2))
        self.assertEqual(stream.call_args.kwargs['container'], 'workload')
        self.assertEqual(stream.call_args.kwargs['command'], ['/bin/sh', '-c', 'cd /workspace && exec /bin/sh'])

    @patch('app.api.terminal.stream')
    @patch('app.api.terminal.resolve_terminal')
    def test_expiration_closes_exec(self, resolve, stream):
        closed = threading.Event()
        remote = MagicMock()
        remote.is_open.return_value = True
        remote.update.side_effect = lambda **kwargs: time.sleep(0.01)
        remote.peek_channel.return_value = False
        remote.close.side_effect = closed.set
        stream.return_value = remote
        resolve.return_value = MagicMock(), 'alice', 'pod-9', time.time() + 0.3, False
        with TestClient(app).websocket_connect('/ws/instances/9/terminal') as ws:
            ws.send_json({'type': 'auth', 'token': 'token'})
            self.assertEqual(ws.receive_json()['type'], 'ready')
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        self.assertTrue(closed.wait(2))

    @patch('app.api.terminal.stream')
    @patch('app.api.terminal.resolve_terminal')
    def test_terminal_output_preserves_ansi(self, resolve, stream):
        remote = MagicMock()
        remote.is_open.return_value = True
        remote.update.side_effect = lambda **kwargs: time.sleep(0.01)
        remote.peek_channel.side_effect = lambda channel: channel == 1 and not remote.read_channel.called
        remote.read_channel.return_value = '\x1b[31mred\x1b[0m\r\n'
        stream.return_value = remote
        resolve.return_value = MagicMock(), 'alice', 'pod-9', time.time() + 30, False
        with TestClient(app).websocket_connect('/ws/instances/9/terminal') as ws:
            ws.send_json({'type': 'auth', 'token': 'token'})
            self.assertEqual(ws.receive_json()['type'], 'ready')
            self.assertEqual(ws.receive_json(), {'type': 'output', 'data': '\x1b[31mred\x1b[0m\r\n'})
        remote.read_all.assert_called()
