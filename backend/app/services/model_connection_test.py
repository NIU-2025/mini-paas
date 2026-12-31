"""Bounded connection tests using fixed, non-sensitive input."""
import json
from threading import BoundedSemaphore

import httpx
from app.core.model_transport import ModelDestinationError, checked_sync_client, network_error_message
from app.knowledge.reranker_client import RerankerClient

_slots = BoundedSemaphore(4)
_MAX_RESPONSE = 65536


class ConnectionTestError(ValueError):
    def __init__(self,message,status_code=None):
        super().__init__(message)
        self.status_code=status_code


def test_connection(snapshot):
    if not _slots.acquire(blocking=False):
        raise ConnectionTestError('连接测试繁忙，请稍后重试')
    try:
        return _test(snapshot)
    finally:
        _slots.release()


def _test(snapshot):
    if snapshot.kind == 'llm' and snapshot.protocol == 'openai_chat':
        url = snapshot.endpoint.rstrip('/') + '/chat/completions'
        body = {'model': snapshot.model_name, 'messages': [{'role':'user', 'content':'Call the test tool.'}],
                'tools': [{'type':'function', 'function': {'name':'connection_test',
                           'description':'Connection test', 'parameters': {'type':'object', 'properties':{}}}}],
                'tool_choice': {'type':'function', 'function': {'name':'connection_test'}}, 'max_tokens': 64}
    elif snapshot.kind == 'reranker' and snapshot.protocol == 'generic':
        url = snapshot.endpoint
        body = {'model':snapshot.model_name, 'query':'test', 'documents':['test'], 'top_n':1}
    else:
        raise ConnectionTestError('不支持该服务协议')
    try:
        with checked_sync_client(snapshot.endpoint, timeout=15) as client:
            with client.stream('POST', url, headers={'Authorization':'Bearer ' + snapshot.api_key}, json=body) as response:
                status = response.status_code
                if status in (401, 403):
                    raise ConnectionTestError('模型服务认证或权限失败',status)
                if status == 429:
                    raise ConnectionTestError('模型服务请求过于频繁',status)
                if not 200 <= status < 300:
                    raise ConnectionTestError('模型服务拒绝请求，请检查地址、模型和协议',status)
                data = bytearray()
                for part in response.iter_bytes():
                    data.extend(part)
                    if len(data) > _MAX_RESPONSE:
                        raise ConnectionTestError('模型服务响应过大')
        result = json.loads(data)
        if snapshot.kind == 'llm':
            calls = result['choices'][0]['message']['tool_calls']
            if not any(c.get('type') == 'function' and c.get('function', {}).get('name') == 'connection_test'
                       for c in calls):
                raise ValueError('missing tool call')
        else:
            RerankerClient.parse(result['results'], 1)
        return {'status':'ok', 'tool_call_supported':True} if snapshot.kind == 'llm' else {'status':'ok'}
    except ConnectionTestError:
        raise
    except (httpx.HTTPError, ModelDestinationError, OSError, TimeoutError) as error:
        raise ConnectionTestError(network_error_message(error)) from None
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise ConnectionTestError('模型服务响应与所选协议不兼容或不支持工具调用') from None
