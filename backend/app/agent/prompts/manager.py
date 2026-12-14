from hashlib import sha256
from pathlib import Path


def knowledge_available():
    from app.core.config import settings
    if not (settings.knowledge_retrieval_enabled and settings.embedding_model and
            settings.embedding_dimensions and settings.qdrant_url and settings.qdrant_api_key):
        return False
    try:
        from tiktoken import get_encoding
        get_encoding(settings.knowledge_tokenizer)
        return bool((Path(__file__).parent / 'templates/knowledge_retrieval.md').read_text(encoding='utf-8').strip())
    except Exception:
        return False


def load_prompt(*, include_write=False, include_image_build=False, include_knowledge=False, directory=None):
    directory = Path(directory) if directory else Path(__file__).parent / 'templates'
    names = ['system.md', 'kubernetes_readonly.md', 'monitoring_diagnosis.md']
    if include_write:
        names.append('kubernetes_write.md')
    if include_image_build:
        names.append('image_build.md')
    if include_knowledge:
        names.append('knowledge_retrieval.md')
    names.append('response_format.md')
    parts = [(directory / name).read_text(encoding='utf-8') for name in names]
    if any(not part.strip() for part in parts):
        raise ValueError('prompt template is empty')
    content = '\n\n'.join(parts)
    return content, sha256(content.encode('utf-8')).hexdigest()
