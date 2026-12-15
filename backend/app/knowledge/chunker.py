import re
import tiktoken

from .errors import IngestionError


def clean(blocks):
    for block in blocks:
        block.text = re.sub(r'\n{3,}', '\n\n', block.text.replace('\r\n', '\n').replace('\x00', '')).strip()
    return [b for b in blocks if b.text]


def split(blocks, *, tokenizer, size, overlap):
    if not 0 <= overlap < size:
        raise IngestionError('chunk_settings', '分块重叠长度必须小于分块长度')
    try:
        encoding = tiktoken.get_encoding(tokenizer)
    except Exception:
        raise IngestionError('tokenizer', '分词器未安装或缓存缺失，请检查 Worker 镜像') from None
    for block in blocks:
        # Keep split points on UTF-8 boundaries, preferring paragraphs or table rows.
        ids = encoding.encode_ordinary(block.text)
        start = 0
        while start < len(ids):
            end = min(start + size, len(ids))
            while end < len(ids) and encoding.decode_single_token_bytes(ids[end])[0] & 0xc0 == 0x80:
                end -= 1
            if end < len(ids):
                for i in range(end, start + max(overlap, size//2), -1):
                    if encoding.decode_single_token_bytes(ids[i-1]).endswith(b'\n'):
                        end = i
                        break
            content = encoding.decode(ids[start:end], errors='strict')
            if content.strip():
                yield content, len(encoding.encode_ordinary(content)), block.locator
            if end == len(ids):
                break
            start = max(start+1, end-overlap)
            while start < end and encoding.decode_single_token_bytes(ids[start])[0] & 0xc0 == 0x80:
                start += 1
