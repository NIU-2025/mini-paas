import json
import logging

from app.core.token_budget import count_text


def size(value):
    return len(json.dumps(value, ensure_ascii=False, default=str).encode())


def pack(data, offset, byte_limit, token_limit):
    result = {**data, 'hits': []}

    def fits(hit):
        encoded = json.dumps({**result, 'hits': [*result['hits'], hit]}, ensure_ascii=False, default=str)
        return len(encoded.encode()) <= byte_limit and count_text(encoded) <= token_limit

    for item in data['hits']:
        hit = dict(item, source_id='K' + str(offset + len(result['hits']) + 1))
        if not fits(hit):
            continue
        result['hits'].append(hit)
    dropped = len(data['hits']) - len(result['hits'])
    if dropped:
        logging.getLogger('uvicorn.error').info('internal_token_budget scene=evidence_pack removed=%s reason=token_or_byte_limit', dropped)
    if data['hits'] and not result['hits']:
        return dict(status='unavailable', warnings=['上下文预算不足'], hits=[])
    return result
