import json

from app.core.config import settings


def size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode())


def pack(data, offset, byte_limit, token_limit):
    import tiktoken
    tokenizer = tiktoken.get_encoding(settings.knowledge_tokenizer)
    result = {**data, 'hits': []}

    def fits(hit):
        encoded = json.dumps({**result, 'hits': [*result['hits'], hit]}, ensure_ascii=False, default=str)
        return len(encoded.encode()) <= byte_limit and len(tokenizer.encode_ordinary(encoded)) <= token_limit

    for item in data['hits']:
        hit = dict(item, source_id='K' + str(offset + len(result['hits']) + 1))
        if not fits(hit):
            text = hit['content']
            hit['truncated'] = True
            left, right = 0, len(text)
            while left < right:
                mid = (left + right + 1)//2
                if fits(dict(hit, content=text[:mid])):
                    left = mid
                else:
                    right = mid-1
            if left < 24:
                break
            prefix = text[:left]
            hit['content'] = prefix.rsplit('\n', 1)[0] if '\n' in prefix[24:] else prefix
        result['hits'].append(hit)
    if data['hits'] and not result['hits']:
        return dict(status='unavailable', warnings=['上下文预算不足'], hits=[])
    return result
