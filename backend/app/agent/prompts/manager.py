from hashlib import sha256
from pathlib import Path


def load_prompt(*, include_write=False, include_image_build=False, directory=None):
    directory = Path(directory) if directory else Path(__file__).parent / 'templates'
    names = ['system.md', 'kubernetes_readonly.md', 'monitoring_diagnosis.md']
    if include_write:
        names.append('kubernetes_write.md')
    if include_image_build:
        names.append('image_build.md')
    names.append('response_format.md')
    parts = [(directory / name).read_text(encoding='utf-8') for name in names]
    if any(not part.strip() for part in parts):
        raise ValueError('prompt template is empty')
    content = '\n\n'.join(parts)
    return content, sha256(content.encode('utf-8')).hexdigest()
