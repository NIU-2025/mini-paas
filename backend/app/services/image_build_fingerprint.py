from hashlib import sha256
import json
import re

from app.services.image_build_registry import prefix


def fingerprint(resolved, files):
    # The rendered context uses a placeholder for the fingerprint label to avoid a hash cycle.
    payload = {'resolved': resolved, 'files': files}
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                             allow_nan=False).encode()).hexdigest()


def image_ref(resolved, digest, length=12):
    name = re.sub('[^a-z0-9]+', '-', resolved['base'].lower()).strip('-') + '-dev'
    if resolved['ssh']:
        name += '-ssh'
    return f'{prefix()}{name}-{digest[:length]}:fp-{digest}'
