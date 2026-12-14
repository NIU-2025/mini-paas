import math

import httpx

from .errors import IngestionError


class EmbeddingClient:
    def __init__(self, config, post=httpx.post):
        self.config = config
        self.post = post

    def embed(self, texts, *, timeout=45):
        c = self.config
        if not all((c.embedding_api_base_url, c.embedding_api_key, c.embedding_model, c.embedding_dimensions)):
            raise IngestionError('embedding_config', '请管理员配置向量服务地址、密钥、模型和维度')
        try:
            response = self.post(c.embedding_api_base_url.rstrip('/') + '/embeddings',
                                 headers={'Authorization': 'Bearer ' + c.embedding_api_key},
                                 json={'model': c.embedding_model, 'input': texts, 'dimensions': c.embedding_dimensions},
                                 timeout=timeout)
        except httpx.TransportError:
            raise IngestionError('embedding_connection', '向量服务连接失败或超时，请稍后再试', True) from None
        # Retries are scheduled by the durable job queue, including after a restart.
        status = response.status_code
        if status >= 300:
            reason = ('向量服务认证失败，请管理员检查密钥' if status in (401, 403)
                      else '向量服务繁忙，请稍后再试' if status in (408, 429) or status >= 500
                      else '向量服务拒绝请求，请检查模型、维度和批次大小')
            raise IngestionError(f'embedding_http_{status}', reason, status in (408, 429) or status >= 500)
        try:
            rows = sorted(response.json()['data'], key=lambda row: row['index'])
            if [r['index'] for r in rows] != list(range(len(texts))):
                raise ValueError
            vectors = [row['embedding'] for row in rows]
            for vector in vectors:
                if not isinstance(vector, list) or len(vector) != c.embedding_dimensions:
                    raise IngestionError('embedding_dimension', '向量维度不匹配，请管理员核对模型和维度配置')
                if not all(type(v) in (float, int) and math.isfinite(v) for v in vector):
                    raise ValueError
            return vectors
        except (KeyError, TypeError, ValueError, OverflowError):
            raise IngestionError('embedding_response', '向量服务返回的数据不完整或格式异常') from None
