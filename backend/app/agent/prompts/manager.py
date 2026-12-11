from hashlib import sha256
from pathlib import Path


def load_prompt():
    directory = Path(__file__).parent / 'templates'
    content = '\n\n'.join((directory / name).read_text(encoding='utf-8') for name in
                           ('system.md', 'kubernetes_readonly.md', 'response_format.md'))
    return content, sha256(content.encode('utf-8')).hexdigest()
