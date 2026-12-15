from hashlib import sha256
from pathlib import Path

DOMAIN_FILES = {
    'readonly': 'kubernetes_readonly.md',
    'monitoring': 'monitoring_diagnosis.md',
    'instance_write': 'kubernetes_write.md',
    'image_build': 'image_build.md',
    'knowledge': 'knowledge_retrieval.md',
}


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


def ordered_domains(domains):
    selected = set(domains)
    if selected.difference(DOMAIN_FILES):
        raise ValueError('unknown prompt domain')
    return tuple(domain for domain in DOMAIN_FILES if domain in selected)


def load_prompt(domains=(), *, include_write=False, include_image_build=False, include_knowledge=False,
                directory=None):
    directory = Path(directory) if directory else Path(__file__).parent / 'templates'
    selected = set(domains)
    # Legacy callers can still opt into individual modules.
    for name, enabled in (('instance_write', include_write), ('image_build', include_image_build),
                          ('knowledge', include_knowledge)):
        if enabled:
            selected.add(name)
    names = ['system.md', *(DOMAIN_FILES[name] for name in ordered_domains(selected)), 'response_format.md']
    parts = [(directory / name).read_text(encoding='utf-8') for name in names]
    if any(not part.strip() for part in parts):
        raise ValueError('prompt template is empty')
    content = '\n\n'.join(parts)
    return content, sha256(content.encode('utf-8')).hexdigest()
