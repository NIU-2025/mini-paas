from app.agent import accounting, retrieval_details as rag
import math
import json
import httpx

from app.core.config import settings
from app.core.model_transport import ModelDestinationError, network_error_message


class RerankerClient:
    def __init__(self, config=None, snapshot=None):
        self.config = settings if config is None else config
        self.snapshot = snapshot

    def rank(self, query, texts, timeout):
        try:
            return self._rank(query, texts, timeout)
        except (ModelDestinationError, httpx.TransportError, OSError) as error:
            raise ValueError(network_error_message(error)) from None

    def _rank(self, query, texts, timeout):
        from app.core.model_transport import checked_sync_client
        config = self.config
        if self.snapshot is not None:
            snapshot = self.snapshot
            body = dict(model=snapshot.model_name, query=query, documents=texts, top_n=len(texts))
            if snapshot.protocol != 'generic':
                raise ValueError('unsupported reranker protocol')
            with checked_sync_client(snapshot.endpoint, timeout=timeout) as client, accounting.reranking(snapshot.model_name, client) as call:
                with client.stream('POST', snapshot.endpoint, json=body,
                    headers={'Authorization': 'Bearer ' + snapshot.api_key}) as result:
                    call.request_id = accounting.identifier(result.headers.get('x-request-id'))
                    data = bytearray()
                    for part in result.iter_bytes():
                        data.extend(part)
                        if len(data) > 262144:
                            raise ValueError('reranker response too large')
                    payload = json.loads(data)
                    if isinstance(payload, dict):
                        call.request_id = call.request_id or accounting.identifier(payload.get('id'))
                        usage = payload.get('usage') or (payload.get('meta') or {}).get('billed_units')
                        call.observe(usage)
                    result.raise_for_status()
                    return self.parse(payload['results'], len(texts))
        body = dict(model=config.reranker_model, query=query, documents=texts, top_n=len(texts))
        if config.reranker_provider != 'generic':
            raise ValueError('unsupported reranker protocol')
        with checked_sync_client(config.reranker_api_url, timeout=timeout) as client:
            result = client.post(config.reranker_api_url, json=body,
                                 headers={'Authorization': 'Bearer ' + config.reranker_api_key})
        result.raise_for_status()
        return self.parse(result.json()['results'], len(texts))

    @staticmethod
    def parse(rows, size):
        scores = {}
        for row in rows:
            index, score = row['index'], row['relevance_score']
            if (type(index) is not int or not 0 <= index < size or index in scores
                    or type(score) not in (int, float) or not math.isfinite(score)):
                raise ValueError('invalid rerank response')
            scores[index] = score
        if len(scores) != size:
            raise ValueError('incomplete rerank response')
        order = sorted(scores, key=scores.get, reverse=True)
        context = rag.ranking.get()
        if context and rag.current.get():
            hits, model = context
            try:
                rows = [rag.candidate(rag.key(hits[index]), before_rank=index + 1,
                                      after_rank=rank, relevance_score=scores[index])
                        for rank, index in enumerate(order[:rag.LIMIT], 1)]
                rag.record(rag.current.get(), rows, total=size, input_count=size, output_count=size, model=model)
            except Exception:
                rag.log.warning('Reranking details omitted')
        return order
