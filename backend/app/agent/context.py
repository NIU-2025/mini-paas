import json
from app.core.token_budget import count_object


def partition_history(messages, summary_until, recent_turns):
    """Keep recent complete turns and a current user message; summarize older messages once."""
    users = [item for item in messages if item.role == 'user']
    pending_user = bool(messages and messages[-1].role == 'user')
    keep_users = max(0, recent_turns) + int(pending_user)
    if not keep_users or len(users) <= keep_users:
        return [], [item for item in messages if item.sequence_no > summary_until]
    cutoff = users[-keep_users].sequence_no
    old = [item for item in messages if summary_until < item.sequence_no < cutoff]
    recent = [item for item in messages if item.sequence_no >= cutoff and item.sequence_no > summary_until]
    return old, recent


def summary_batch(messages, token_budget):
    groups = []
    for item in messages:
        if item.role == 'user' or not groups:
            groups.append([])
        groups[-1].append(item)
    selected = []
    for group in groups:
        candidate = selected + group
        if count_object([{'role': item.role, 'content': item.content} for item in candidate]) > token_budget:
            break
        selected = candidate
    return selected


def clip_history(history, token_budget):
    groups = []
    for role, content in history:
        if role == 'user' or not groups:
            groups.append([])
        groups[-1].append((role, content))
    selected = []
    for group in reversed(groups):
        candidate = group + selected
        if selected and count_object(candidate) > token_budget:
            break
        selected = candidate
    return selected
