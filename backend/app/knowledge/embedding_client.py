from app.services.system_logs import observe as observe_event
import logging
import math
import re

import httpx

from .errors import IngestionError

log = logging.getLogger(__name__)


def _vectors(rows, count, dimension):
    if not isinstance(rows, list):
        raise IngestionError('embedding_data_format', '向量服务返回的 data 不是列表')
    if len(rows) != count:
        raise IngestionError('embedding_count', f'请求了 {count} 条文本，向量服务返回了 {len(rows)} 条结果')
    vectors = [None] * count
    for row in rows:
        index = row.get('index') if isinstance(row, dict) else None
        if type(index) is not int or not 0 <= index < count or vectors[index] is not None:
            raise IngestionError('embedding_index', '向量服务返回的序号缺失、重复或越界')
        vector = row.get('embedding')
        if not isinstance(vector, list) or not all(
            type(v) in (float, int) and abs(v) <= 3.4028234663852886e38 and math.isfinite(v) for v in vector
        ):
            raise IngestionError('embedding_format', '向量数据格式异常，请检查服务是否返回有效的数值列表')
        if len(vector) != dimension:
            raise IngestionError('embedding_dimension', f'向量实际为 {len(vector)} 维，配置要求 {dimension} 维，请核对模型')
        vectors[index] = vector
    return vectors


def checked_post(url, **kwargs):
    from app.core.model_transport import checked_sync_client, ModelDestinationError, network_error_message
    try:
        with checked_sync_client(url, timeout=kwargs['timeout']) as client:
            with client.stream('POST', url, **kwargs) as response:
                content = bytearray()
                for part in response.iter_bytes(chunk_size=65536):
                    content.extend(part)
                    if len(content) > 32 * 1024**2:
                        raise IngestionError('embedding_size', '向量响应过大，请减小批次')
                return httpx.Response(response.status_code, content=bytes(content))
    except (ModelDestinationError, httpx.TransportError, OSError) as error:
        raise IngestionError('embedding_connection', network_error_message(error),
                             not isinstance(error, ModelDestinationError)) from None


class EmbeddingClient:
    def __init__(self, config, post=checked_post):
        self.config = config
        self.post = post

    @observe_event('embedding', 'embedding', success='completed')
    def embed(self, texts, *, timeout=45):
        c = self.config
        if not all((c.embedding_api_base_url, c.embedding_api_key, c.embedding_model, c.embedding_dimensions)):
            raise IngestionError('embedding_config', '请管理员配置向量服务地址、密钥、模型和维度')
        payload = {'model': c.embedding_model, 'input': texts}
        if c.embedding_model != 'Qwen/Qwen3-VL-Embedding-8B':
            payload['dimensions'] = c.embedding_dimensions
        try:
            response = self.post(c.embedding_api_base_url.rstrip('/') + '/embeddings',
                                 headers={'Authorization': 'Bearer ' + c.embedding_api_key},
                                 json=payload,
                                 timeout=timeout)
        except httpx.TransportError:
            log.warning('embedding_connection requested=%d', len(texts))
            raise IngestionError('embedding_connection', '向量服务连接失败或超时，请稍后再试', True) from None
        # Retries are scheduled by the durable job queue, including after a restart.
        status = response.status_code
        from app.services.system_logs import emit_event
        emit_event('model','embedding_request','succeeded' if 200 <= status < 300 else 'failed',
                   dependency='embedding',model_kind='embedding',http_status=status,count=len(texts),
                   provider_request_id=response.headers.get('x-request-id') if hasattr(response,'headers') else None,
                   code=None if 200<=status<300 else f'EMBEDDING_HTTP_{status}')
        trace = response.headers.get('x-siliconcloud-trace-id', '-')
        if not re.fullmatch(r'[a-zA-Z0-9._:-]{1,128}', trace) or c.embedding_api_key in trace:
            trace = '-'
        returned, dimensions = None, []
        diagnostic = 'http_status=%s x-siliconcloud-trace-id=%s requested=%d returned=%s dimensions=%s'
        try:
            if not 200 <= status < 300:
                retry = status in (408, 429) or status >= 500
                reason = ('向量服务认证失败，请管理员检查密钥' if status in (401, 403)
                          else '向量服务繁忙，请稍后再试' if retry
                          else '向量服务拒绝请求，请检查模型、维度和批次大小')
                raise IngestionError(f'embedding_http_{status}', reason, retry)
            try:
                body = response.json()
            except ValueError:
                raise IngestionError('embedding_json', '向量服务未返回有效的 JSON 数据') from None
            if not isinstance(body, dict) or 'data' not in body:
                raise IngestionError('embedding_missing_data', '向量服务响应缺少 data 字段')
            rows = body['data']
            if isinstance(rows, list):
                returned = len(rows)
                dimensions = sorted({len(r['embedding']) for r in rows
                                     if isinstance(r, dict) and isinstance(r.get('embedding'), list)})
            vectors = _vectors(rows, len(texts), c.embedding_dimensions)
        except IngestionError as exc:
            log.warning('%s ' + diagnostic, exc.code, status, trace, len(texts), returned, dimensions)
            raise
        log.info('embedding_ok ' + diagnostic, status, trace, len(texts), returned, dimensions)
        return vectors
