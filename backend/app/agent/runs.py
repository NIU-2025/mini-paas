from datetime import datetime, timedelta, timezone
from uuid import uuid4
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from app.models.agent import AgentConversation, AgentMessage, AgentRun


class RunConflict(Exception):
    pass


class ConversationNotFound(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def begin_run(db, user_id, conversation_id, request_id, message, model_name, prompt_version):
    conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
        AgentConversation.user_id == user_id).with_for_update()).first()
    if conversation is None:
        raise ConversationNotFound()
    previous = db.scalars(select(AgentRun).where(AgentRun.user_id == user_id, AgentRun.request_id == request_id)).first()
    if previous is not None:
        if previous.conversation_id != conversation_id:
            raise RunConflict('request_id belongs to another conversation')
        db.rollback()
        return previous, False
    if conversation.status != 'active' or conversation.active_run_id:
        raise RunConflict('conversation is busy or archived')
    now = utcnow()
    run = AgentRun(id=str(uuid4()), conversation_id=conversation_id, user_id=user_id, request_id=request_id,
                   status='running', model_name=model_name, prompt_version=prompt_version, started_at=now, heartbeat_at=now)
    sequence = db.scalar(select(func.coalesce(func.max(AgentMessage.sequence_no), 0)).where(
        AgentMessage.conversation_id == conversation_id)) + 1
    db.add(run)
    user_message = AgentMessage(conversation_id=conversation_id, sequence_no=sequence, run_id=run.id,
                                role='user', message_type='text', content=message, message_status='complete')
    db.add(user_message)
    from app.agent.memory import remember_explicit
    db.flush()
    remember_explicit(db, user_id, conversation_id, user_message.id, message)
    conversation.active_run_id = run.id
    conversation.last_message_at = now
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise RunConflict('request already exists') from error
    return run, True


def finish_run(db, user_id, conversation_id, run_id, status, content=None, error_code=None, token_usage=None):
    if status not in ('succeeded', 'failed', 'cancelled', 'interrupted'):
        raise ValueError('invalid terminal status')
    conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
        AgentConversation.user_id == user_id).with_for_update()).first()
    run = db.scalars(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id).with_for_update()).first()
    if run is None or conversation is None or conversation.active_run_id != run_id:
        db.rollback()
        return False
    now = utcnow()
    if content:
        sequence = db.scalar(select(func.coalesce(func.max(AgentMessage.sequence_no), 0)).where(
            AgentMessage.conversation_id == conversation_id)) + 1
        db.add(AgentMessage(conversation_id=conversation_id, sequence_no=sequence, run_id=run_id,
                            role='assistant', message_type='text', content=content,
                            message_status='complete' if status == 'succeeded' else 'partial'))
        conversation.last_message_at = now
    run.status = status
    run.error_code = error_code
    run.token_usage = token_usage
    run.finished_at = now
    run.duration_ms = max(0, int((now - run.started_at).total_seconds() * 1000)) if run.started_at else None
    conversation.active_run_id = None
    db.commit()
    return True


def recover_stale_runs(db, timeout_seconds):
    cutoff = utcnow() - timedelta(seconds=max(1, timeout_seconds) + 60)
    stale = or_(AgentRun.heartbeat_at < cutoff,
                and_(AgentRun.heartbeat_at.is_(None), AgentRun.created_at < cutoff))
    rows = db.execute(select(AgentRun.id, AgentRun.conversation_id, AgentRun.user_id).where(
        AgentRun.status.in_(['queued', 'running']), stale).limit(100)).all()
    db.rollback()
    recovered = 0
    for run_id, conversation_id, user_id in rows:
        conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
            AgentConversation.user_id == user_id).with_for_update()).first() if conversation_id else None
        run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
        if run and run.status in ('queued', 'running') and (run.heartbeat_at or run.created_at) < cutoff:
            run.status = 'interrupted'
            run.error_code = 'RUN_INTERRUPTED'
            run.finished_at = utcnow()
            if conversation and conversation.active_run_id == run.id:
                conversation.active_run_id = None
            recovered += 1
        db.commit()
    return recovered
