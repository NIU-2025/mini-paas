"""Authenticated, non-persistent Kubernetes exec sessions."""
import asyncio
import json
import logging
import queue
import threading
import time
from types import SimpleNamespace

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from kubernetes.stream import stream
from sqlalchemy import select
from websocket import setdefaulttimeout

from app.api.auth_dependencies import authenticated_user
from app.core.security import decode_access_token
from app.db.session import SessionLocal
from app.models import Instance
from app.services.instance_lifecycle import instance_pods, verify_ownership
from app.services.instance_reconciler import pod_ready
from app.services.namespace_service import make_clients

router = APIRouter()
logger = logging.getLogger('uvicorn.error')
AUTH_TIMEOUT = 5
# The Kubernetes client's stream adapter does not forward _request_timeout to
# websocket-client's handshake. Bound that socket operation as well as writes.
setdefaulttimeout(8)


def resolve_terminal(token, instance_id):
    """Authenticate and detach identity before making Kubernetes calls."""
    with SessionLocal() as db:
        user = authenticated_user(token, db)
        claims = decode_access_token(token)
        instance = db.scalars(select(Instance).where(Instance.id == instance_id, Instance.user_id == user.id)).first()
        if (instance is None or instance.creation_status != 'created' or instance.desired_state != 'running'
                or instance.operation_status != 'idle' or user.namespace_status != 'ready'):
            raise HTTPException(status_code=409, detail='实例不可连接')
        owner = SimpleNamespace(id=user.id, namespace_name=user.namespace_name)
        target = SimpleNamespace(id=instance.id, user_id=instance.user_id)
        expires = float(claims['exp'])
        ssh_capable = bool(getattr(instance, 'ssh_capable_snapshot', False))
    core, _ = make_clients()
    pods = [pod for pod in instance_pods(core, owner, target)
            if pod.status.phase == 'Running' and pod_ready(pod) and pod.metadata.creation_timestamp]
    pods.sort(key=lambda pod: pod.metadata.creation_timestamp, reverse=True)
    for candidate in pods:
        verify_ownership(candidate, owner, target)
        if not any(c.name == 'workload' for c in (candidate.spec.containers or [])):
            continue
        # Detect a Pod replaced between the list and read before opening exec.
        current = core.read_namespaced_pod(candidate.metadata.name, owner.namespace_name, _request_timeout=8)
        verify_ownership(current, owner, target)
        if (current.metadata.uid == candidate.metadata.uid and current.status.phase == 'Running'
                and pod_ready(current) and any(c.name == 'workload' for c in (current.spec.containers or []))):
            return core, owner.namespace_name, current.metadata.name, expires, ssh_capable
    raise HTTPException(status_code=409, detail='实例没有可用的 Pod')


class ExecBridge:
    """One worker owns the blocking Kubernetes websocket for the whole session."""
    def __init__(self, loop, core, namespace, pod, ssh_capable=False):
        self.loop, self.core, self.namespace, self.pod = loop, core, namespace, pod
        self.ssh_capable = ssh_capable
        self.incoming = queue.Queue(maxsize=128)
        self.events = asyncio.Queue(maxsize=256)
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True, name='terminal-exec')

    def emit(self, event):
        def put():
            try:
                self.events.put_nowait(event)
            except asyncio.QueueFull:
                self.stopped.set()
                while not self.events.empty():
                    self.events.get_nowait()
                self.events.put_nowait({'type': 'error', 'message': '终端输出过快，连接已关闭'})
                self.events.put_nowait({'type': 'closed'})
        try:
            self.loop.call_soon_threadsafe(put)
        except RuntimeError:
            self.stopped.set()

    def run(self):
        ws = None
        try:
            command = (['runuser', '-u', 'developer', '--', '/bin/sh', '-c', 'cd /workspace && exec /bin/sh']
                       if self.ssh_capable else ['/bin/sh', '-c', 'cd /workspace && exec /bin/sh'])
            ws = stream(self.core.connect_get_namespaced_pod_exec, self.pod, self.namespace,
                container='workload', command=command,
                stdin=True, stdout=True, stderr=True, tty=True, _preload_content=False, _request_timeout=8)
            if self.stopped.is_set():
                return
            self.emit({'type': 'ready', 'pod_name': self.pod})
            while not self.stopped.is_set() and ws.is_open():
                for _ in range(32):
                    try:
                        message = self.incoming.get_nowait()
                    except queue.Empty:
                        break
                    if message['type'] == 'input':
                        ws.write_stdin(message['data'])
                    else:
                        ws.write_channel(4, json.dumps({'Width': message['cols'], 'Height': message['rows']}))
                ws.update(timeout=0.1)
                for channel in (1, 2):
                    if ws.peek_channel(channel):
                        self.emit({'type': 'output', 'data': ws.read_channel(channel)})
                if ws.peek_channel(3):
                    status = ws.read_channel(3)
                    if 'Failure' in status:
                        self.emit({'type': 'error', 'message': '终端启动失败，请确认镜像包含 /bin/sh 且 /workspace 可用'})
                # WSClient also keeps a combined output buffer; drain it to bound memory.
                ws.read_all()
        except Exception as error:
            logger.warning('Terminal connection failed: %s', type(error).__name__)
            self.emit({'type': 'error', 'message': '终端连接失败，请检查实例和集群状态'})
        finally:
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
            self.emit({'type': 'closed'})


def valid_message(message):
    if not isinstance(message, dict):
        return False
    if message.get('type') == 'input':
        return set(message) == {'type', 'data'} and isinstance(message['data'], str) and len(message['data']) <= 16384
    if message.get('type') == 'resize':
        return (set(message) == {'type', 'cols', 'rows'} and all(type(message[k]) is int and 1 <= message[k] <= 1000 for k in ('cols', 'rows')))
    return False


@router.websocket('/ws/instances/{instance_id}/terminal')
async def terminal(websocket: WebSocket, instance_id: int):
    await websocket.accept()
    bridge = None
    try:
        try:
            auth = await asyncio.wait_for(websocket.receive_json(), timeout=AUTH_TIMEOUT)
            if not isinstance(auth, dict) or set(auth) != {'type', 'token'} or auth['type'] != 'auth' or not isinstance(auth['token'], str) or len(auth['token']) > 8192:
                raise ValueError('invalid authentication message')
            core, namespace, pod, expires, ssh_capable = await asyncio.to_thread(resolve_terminal, auth['token'], instance_id)
            del auth
        except (asyncio.TimeoutError, ValueError, HTTPException):
            await websocket.close(code=4401)
            return
        if expires <= time.time():
            await websocket.close(code=4401)
            return
        bridge = ExecBridge(asyncio.get_running_loop(), core, namespace, pod, ssh_capable)
        bridge.thread.start()

        async def receive():
            while True:
                message = await websocket.receive_json()
                if not valid_message(message):
                    await websocket.close(code=4400)
                    return
                try:
                    bridge.incoming.put_nowait(message)
                except queue.Full:
                    await websocket.close(code=1013)
                    return

        async def send():
            while True:
                event = await bridge.events.get()
                if event['type'] in ('ready','error'):
                    from app.services.system_logs import emit_event
                    emit_event('terminal','exec','succeeded' if event['type']=='ready' else 'failed',
                               namespace=namespace,resource_id=instance_id,dependency='kubernetes')
                if event['type'] == 'closed':
                    await websocket.close(code=1000)
                    return
                await websocket.send_json(event)

        tasks = [asyncio.create_task(receive()), asyncio.create_task(send())]
        try:
            await asyncio.wait(tasks, timeout=max(0, expires - time.time()), return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as error:
        logger.warning('Terminal request failed: %s', type(error).__name__)
        try:
            await websocket.send_json({'type': 'error', 'message': '终端暂不可用，请稍后重试'})
        except Exception:
            pass
    finally:
        if bridge is not None:
            bridge.stopped.set()
            await asyncio.to_thread(bridge.thread.join, 2)
        try:
            await websocket.close(code=1000)
        except (RuntimeError, WebSocketDisconnect, OSError):
            pass
