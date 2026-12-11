import json
import re
from hashlib import sha256
from sqlalchemy import or_, select
from app.agent.runs import utcnow
from app.models.agent import AgentMemory


_SENSITIVE = re.compile(r'(?i)password|passwd|secret|token|api[_ -]?key|密码|密钥|凭据|私钥|\bsk-[a-z0-9_-]+')


def explicit_memory(message):
    match = re.match(r'^(?:请)?记住(?:[:：，,\s]+|(?=我))(.+)$', message.strip())
    if not match:
        return None
    value = match.group(1).strip()
    if not value or len(value) > 500 or _SENSITIVE.search(value) or re.search(r'[A-Za-z0-9_\-]{32,}', value):
        return None
    return value


def select_relevant_memories(memories, question, token_budget):
    terms = set(re.findall(r'[\u4e00-\u9fff]|[a-z0-9]{3,}', question.lower()))
    result, remaining = [], max(0, token_budget * 4)
    for memory in memories:
        if memory['status'] != 'active':
            continue
        value = memory['memory_value']
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if _SENSITIVE.search(text) or not terms.intersection(re.findall(r'[\u4e00-\u9fff]|[a-z0-9]{3,}', text.lower())):
            continue
        if len(text) <= remaining:
            result.append(text)
            remaining -= len(text)
    return result


def remember_explicit(db, user_id, conversation_id, message_id, message):
    value = explicit_memory(message)
    if not value:
        return False
    key = sha256(value.encode('utf-8')).hexdigest()
    existing = db.scalars(select(AgentMemory).where(AgentMemory.user_id == user_id,
        AgentMemory.memory_type == 'fact', AgentMemory.memory_key == key)).first()
    if existing is None:
        db.add(AgentMemory(user_id=user_id, memory_type='fact', memory_key=key, memory_value=value,
                           source_conversation_id=conversation_id, source_message_id=message_id, status='active', version=1))
    else:
        existing.status = 'active'
        existing.version += 1
    return True


def relevant_memories(db, user_id, question, token_budget):
    now = utcnow()
    items = db.scalars(select(AgentMemory).where(AgentMemory.user_id == user_id, AgentMemory.status == 'active',
        or_(AgentMemory.expires_at.is_(None), AgentMemory.expires_at > now)).order_by(AgentMemory.updated_at.desc()).limit(100)).all()
    return select_relevant_memories([{'status': item.status, 'memory_value': item.memory_value} for item in items], question, token_budget)
