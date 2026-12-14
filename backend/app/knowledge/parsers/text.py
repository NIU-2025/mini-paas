import re
from . import Block


def read_text(path):
    raw = path.read_bytes()
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('gb18030')


def plain(path):
    yield Block(read_text(path), {})


def markdown(path):
    headings, lines = {}, []
    fence = None
    for line in read_text(path).splitlines():
        marker = re.match(r'^\s*(\x60{3,}|~~~+)', line)
        if marker:
            char = marker[1][0]
            fence = None if fence == char else (fence or char)
        match = not fence and re.match(r'^ {0,3}(#{1,6})\s+(.+)$', line)
        if match:
            if lines:
                yield Block('\n'.join(lines), {'heading': ' / '.join(headings.values())})
            level = len(match[1])
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = match[2].strip()[:256]
            lines = []
        lines.append(line)
    if lines:
        yield Block('\n'.join(lines), {'heading': ' / '.join(headings.values())})
