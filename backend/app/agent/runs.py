from datetime import datetime, timedelta, timezone
from uuid import uuid4
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from app.models.agent import AgentConversation, AgentMessage, AgentRun, OperationAudit, AgentToolExecution


class RunConflict(Exception):
    pass


class ConversationNotFound(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def fallback_conversation_title(db, user_id):
    count = db.scalar(select(func.count()).select_from(AgentConversation).where(AgentConversation.user_id == user_id))
    return f'会话{count}'


def begin_run(db, user_id, conversation_id, request_id, message, model_name, prompt_version, *, personal_models=False, require_reranker=False):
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
                   accounting_version=1, status='running', model_name=model_name, prompt_version=prompt_version, graph_version='phase2-v1', started_at=now, heartbeat_at=now)
    sequence = db.scalar(select(func.coalesce(func.max(AgentMessage.sequence_no), 0)).where(
        AgentMessage.conversation_id == conversation_id)) + 1
    if sequence == 1 and getattr(conversation, 'title_state', 'manual') == 'default':
        conversation.title = fallback_conversation_title(db, user_id)
        conversation.title_state = 'pending'
    db.add(run)
    user_message = AgentMessage(conversation_id=conversation_id, sequence_no=sequence, run_id=run.id,
                                role='user', message_type='text', content=message, message_status='complete')
    db.add(user_message)
    from app.agent.memory import remember_explicit
    db.flush()
    if personal_models:
        from app.services.agent_model_binding import bind_run
        from app.services.personal_model_config import resolve_version
        binding = bind_run(db, user_id, run.id)
        if require_reranker and not binding.reranker_version_id:
            from app.services.personal_model_config import ModelConfigError
            raise ModelConfigError('知识库问答需要先配置个人重排序模型')
        if require_reranker:
            resolve_version(db, user_id, 'reranker', binding.reranker_version_id)
        run.model_name = resolve_version(db, user_id, 'llm', binding.llm_version_id).model_name
    remember_explicit(db, user_id, conversation_id, user_message.id, message)
    conversation.active_run_id = run.id
    conversation.last_message_at = now
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise RunConflict('request already exists') from error
    return run, True


def finish_run(db, user_id, conversation_id, run_id, status, content=None, error_code=None, token_usage=None,
               *, lease_owner=None, execution_epoch=None, sources=None, plan_cancel=False):
    from app.services import system_logs
    context = system_logs.context.get().get('health',{}).get('business_context')
    metadata = {'knowledge_sources':sources} if sources else {}
    summary = system_logs.context.get().get('health',{}).get('result_summary')
    if summary:
        metadata['result_summary'] = dict(summary,status=status)
    if status in ('succeeded','partial') and context:
        metadata['business_context'] = dict(context,run_id=run_id)
    if status not in ('succeeded', 'partial', 'failed', 'cancelled', 'interrupted'):
        raise ValueError('invalid terminal status')
    conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
        AgentConversation.user_id == user_id).with_for_update()).first()
    run = db.scalars(select(AgentRun).where(AgentRun.id == run_id, AgentRun.user_id == user_id).with_for_update()).first()
    if (run is None or conversation is None or conversation.active_run_id != run_id or
            (plan_cancel and (run.graph_version != 'multi-op-v1' or not run.cancel_requested_at or status != 'cancelled')) or
            (execution_epoch is None and not plan_cancel and run.status not in ('queued', 'running', 'preparing_approval')) or
            (execution_epoch is not None and (run.execution_epoch != execution_epoch or
             run.lease_owner != lease_owner or not run.lease_until or run.lease_until <= utcnow()))):
        db.rollback()
        return False
    now = utcnow()
    if run.status == 'preparing_approval' and getattr(run, 'graph_version', None) == 'multi-op-v1' and not plan_cancel:
        # A durable proposal is recovered separately, even if its SSE stream disconnected.
        db.rollback()
        return False
    if run.status == 'preparing_approval' and not plan_cancel:
        operation = db.scalars(select(OperationAudit).where(OperationAudit.run_id == run_id).with_for_update()).first()
        if operation and operation.approval_status == 'pending' and not operation.intent_committed_at:
            operation.approval_status = 'cancelled'
            operation.execution_status = 'cancelled'
            operation.finished_at = now
            tool = db.scalars(select(AgentToolExecution).where(AgentToolExecution.operation_id == operation.operation_id)).first()
            if tool:
                tool.execution_status = 'cancelled'
                tool.finished_at = now
    if content:
        sequence = db.scalar(select(func.coalesce(func.max(AgentMessage.sequence_no), 0)).where(
            AgentMessage.conversation_id == conversation_id)) + 1
        db.add(AgentMessage(conversation_id=conversation_id, sequence_no=sequence, run_id=run_id,
                            role='assistant', message_type='text', content=content,
                            message_metadata=metadata or None,
                            message_status='complete' if status == 'succeeded' or (not summary and getattr(run, 'graph_version', None) == 'multi-op-v1') else 'partial'))
        conversation.last_message_at = now
    if status in ('cancelled','failed','interrupted'):
        db.execute(update(AgentToolExecution).where(AgentToolExecution.run_id==run_id,
            AgentToolExecution.execution_status=='started',AgentToolExecution.operation_id.is_(None))
            .values(execution_status='cancelled' if status=='cancelled' else 'failed',
                    error_code=error_code or 'RUN_CANCELLED',finished_at=now))
    from app.services.system_logs import finish_health
    finish_health(run,status)
    run.status = status
    run.error_code = error_code
    if token_usage is not None and not getattr(run, 'accounting_version', 0):
        run.token_usage = token_usage
    run.finished_at = now
    run.duration_ms = max(0, int((now - run.started_at).total_seconds() * 1000) - (run.approval_wait_ms or 0)) if run.started_at else None
    conversation.active_run_id = None
    db.commit()
    return True


def recover_stale_runs(db, timeout_seconds):
    cutoff = utcnow() - timedelta(seconds=max(1, timeout_seconds) + 60)
    stale = or_(AgentRun.heartbeat_at < cutoff,
                and_(AgentRun.heartbeat_at.is_(None), AgentRun.created_at < cutoff))
    rows = db.execute(select(AgentRun.id, AgentRun.conversation_id, AgentRun.user_id).where(
        AgentRun.status.in_(['queued', 'running']), stale,
        or_(AgentRun.lease_until.is_(None), AgentRun.lease_until < utcnow())).limit(100)).all()
    db.rollback()
    recovered = 0
    for run_id, conversation_id, user_id in rows:
        conversation = db.scalars(select(AgentConversation).where(AgentConversation.id == conversation_id,
            AgentConversation.user_id == user_id).with_for_update()).first() if conversation_id else None
        run = db.scalars(select(AgentRun).where(AgentRun.id == run_id).with_for_update()).first()
        if (run and run.status in ('queued', 'running') and (run.heartbeat_at or run.created_at) < cutoff and
                (run.lease_until is None or run.lease_until < utcnow())):
            run.health_status = 'interrupted'
            run.status = 'interrupted'
            run.error_code = 'RUN_INTERRUPTED'
            db.execute(update(AgentToolExecution).where(AgentToolExecution.run_id==run_id,
                AgentToolExecution.execution_status=='started', AgentToolExecution.operation_id.is_(None))
                .values(execution_status='failed',error_code='RUN_INTERRUPTED',finished_at=utcnow()))
            run.finished_at = utcnow()
            if conversation and conversation.active_run_id == run.id:
                conversation.active_run_id = None
            recovered += 1
        db.commit()
    return recovered
