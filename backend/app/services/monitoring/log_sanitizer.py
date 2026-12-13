import re

_CREDENTIAL = re.compile(
    r"""(?i)(["']?[\w.-]*(?:password|passwd|pwd|token|secret|api[_-]?key|authorization)["']?\s*[=:]\s*)"""
    r"""(?:(?:bearer|basic)\s+)?(?:"[^"\n]*"|'[^'\n]*'|[^\s,;}]+)"""
)


def redact(text, limit=12000):
    text = re.sub(r'(?im)\b(?:set-)?cookie\s*[:=][^\r\n]*', 'Cookie: [REDACTED]', text or '')
    text = re.sub(r'(?is)-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)',
                  '[REDACTED]', text)
    text = re.sub(r'(?i)(://)[^/\s@]+@', r'\1[REDACTED]@', text)
    text = re.sub(r"""(?i)\b(bearer|basic)\s+[^\s,;"']+""", r'\1 [REDACTED]', text)
    text = _CREDENTIAL.sub(r'\1[REDACTED]', text)
    return text[:limit]
