import math
import httpx

from app.core.config import settings


class RerankerClient:
    def rank(self, query, texts, timeout):
        body = dict(model=settings.reranker_model, query=query, documents=texts, top_n=len(texts))
        if settings.reranker_provider != 'generic':
            raise ValueError('unsupported reranker protocol')
        result = httpx.post(settings.reranker_api_url, json=body, timeout=timeout,
                            headers={'Authorization': 'Bearer ' + settings.reranker_api_key})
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
        return sorted(scores, key=scores.get, reverse=True)
