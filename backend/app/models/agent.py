from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.mysql import BIGINT, LONGTEXT, MEDIUMTEXT
from sqlalchemy.orm import mapped_column
from app.db.base import Base


class AgentConversation(Base):
    __tablename__ = 'agent_conversations'
    __table_args__ = (Index('ix_agent_conversations_user_updated', 'user_id', 'updated_at'),
                      Index('ix_agent_conversations_user_status_updated', 'user_id', 'status', 'updated_at'))
    id = mapped_column(String(36), primary_key=True)
    user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    title = mapped_column(String(128), nullable=False)
    title_state = mapped_column(String(16), nullable=False, server_default='manual')
    status = mapped_column(String(16), nullable=False, server_default='active')
    summary = mapped_column(MEDIUMTEXT)
    summary_until_sequence_no = mapped_column(Integer, nullable=False, server_default='0')
    active_run_id = mapped_column(String(36))
    last_message_at = mapped_column(DateTime)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())


class AgentMessage(Base):
    __tablename__ = 'agent_messages'
    __table_args__ = (UniqueConstraint('conversation_id', 'sequence_no', name='uq_agent_message_sequence'),
                      Index('ix_agent_messages_conversation_created', 'conversation_id', 'created_at'))
    id = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    conversation_id = mapped_column(String(36), ForeignKey('agent_conversations.id', ondelete='CASCADE'), nullable=False)
    sequence_no = mapped_column(Integer, nullable=False)
    run_id = mapped_column(String(36), index=True)
    role = mapped_column(String(16), nullable=False)
    message_type = mapped_column(String(24), nullable=False, server_default='text')
    content = mapped_column(LONGTEXT, nullable=False)
    tool_name = mapped_column(String(100))
    tool_call_id = mapped_column(String(64), index=True)
    message_status = mapped_column(String(16), nullable=False, server_default='complete')
    message_metadata = mapped_column('metadata', JSON)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())


class AgentMemory(Base):
    __tablename__ = 'agent_memories'
    __table_args__ = (UniqueConstraint('user_id', 'memory_type', 'memory_key', name='uq_agent_memory_key'),
                      Index('ix_agent_memories_user_status', 'user_id', 'status'))
    id = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    memory_type = mapped_column(String(32), nullable=False)
    memory_key = mapped_column(String(128), nullable=False)
    memory_value = mapped_column(JSON, nullable=False)
    source_conversation_id = mapped_column(String(36), ForeignKey('agent_conversations.id', ondelete='SET NULL'))
    source_message_id = mapped_column(BIGINT(unsigned=True), ForeignKey('agent_messages.id', ondelete='SET NULL'))
    status = mapped_column(String(16), nullable=False, server_default='pending')
    version = mapped_column(Integer, nullable=False, server_default='1')
    expires_at = mapped_column(DateTime, index=True)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())


class AgentRun(Base):
    __tablename__ = 'agent_runs'
    health_status = mapped_column(String(64))
    failure_step_id = mapped_column(String(64))
    failure_event_id = mapped_column(String(64))
    __table_args__ = (UniqueConstraint('user_id', 'request_id', name='uq_agent_run_request'),
                      Index('ix_agent_runs_conversation_created', 'conversation_id', 'created_at'),
                      Index('ix_agent_runs_user_created', 'user_id', 'created_at'),
                      Index('ix_agent_runs_status_heartbeat', 'status', 'heartbeat_at'))
    id = mapped_column(String(36), primary_key=True)
    conversation_id = mapped_column(String(36), ForeignKey('agent_conversations.id', ondelete='SET NULL'))
    user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    request_id = mapped_column(String(64), nullable=False)
    trace_id = mapped_column(String(64), index=True)
    status = mapped_column(String(20), nullable=False)
    model_name = mapped_column(String(128))
    prompt_version = mapped_column(String(64))
    graph_version = mapped_column(String(64))
    checkpoint_deleted_at = mapped_column(DateTime, index=True)
    execution_epoch = mapped_column(BIGINT, nullable=False, server_default='0')
    lease_owner = mapped_column(String(64))
    lease_until = mapped_column(DateTime)
    approval_wait_started_at = mapped_column(DateTime)
    approval_wait_ms = mapped_column(BIGINT, nullable=False, server_default='0')
    trace_ids = mapped_column(JSON)
    error_code = mapped_column(String(64))
    error_message = mapped_column(Text)
    accounting_version = mapped_column(Integer, nullable=False, server_default='0')
    accounting_incomplete = mapped_column(Boolean, nullable=False, server_default='0')
    token_usage = mapped_column(JSON)
    started_at = mapped_column(DateTime)
    finished_at = mapped_column(DateTime)
    heartbeat_at = mapped_column(DateTime)
    cancel_requested_at = mapped_column(DateTime)
    duration_ms = mapped_column(BIGINT)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())


class AgentToolExecution(Base):
    __tablename__ = 'agent_tool_executions'
    __table_args__ = (Index('ix_agent_tool_run_started', 'run_id', 'started_at'),
                      Index('ix_agent_tool_user_created', 'user_id', 'created_at'),
                      Index('ix_agent_tool_name_created', 'tool_name', 'created_at'),
                      Index('ix_agent_tool_status_created', 'execution_status', 'created_at'))
    id = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    run_id = mapped_column(String(36), ForeignKey('agent_runs.id', ondelete='CASCADE'), nullable=False)
    conversation_id = mapped_column(String(36), ForeignKey('agent_conversations.id', ondelete='SET NULL'))
    user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    attempt_key = mapped_column(String(64), unique=True)
    tool_call_id = mapped_column(String(64), index=True)
    operation_id = mapped_column(String(36), index=True)
    tool_name = mapped_column(String(100), nullable=False)
    arguments = mapped_column(JSON)
    risk_level = mapped_column(String(16), nullable=False, server_default='readonly')
    authorization_status = mapped_column(String(16), nullable=False)
    execution_status = mapped_column(String(20), nullable=False)
    result_summary = mapped_column(Text)
    error_code = mapped_column(String(64))
    started_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    finished_at = mapped_column(DateTime)
    duration_ms = mapped_column(BIGINT)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())


class AgentOperationPlan(Base):
    __tablename__ = 'agent_operation_plans'
    __table_args__ = (UniqueConstraint('run_id', name='uq_agent_plan_run'),
                      Index('ix_agent_plan_status_updated', 'status', 'updated_at'))
    id = mapped_column(String(36), primary_key=True)
    run_id = mapped_column(String(36), ForeignKey('agent_runs.id', ondelete='CASCADE'), nullable=False)
    user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    status = mapped_column(String(24), nullable=False)
    total_items = mapped_column(Integer, nullable=False)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())
    finished_at = mapped_column(DateTime)


class AgentOperationPlanItem(Base):
    __tablename__ = 'agent_operation_plan_items'
    __table_args__ = (UniqueConstraint('plan_id', 'sequence_no', name='uq_agent_plan_sequence'),
                      UniqueConstraint('operation_id', name='uq_agent_plan_operation'))
    id = mapped_column(String(36), primary_key=True)
    plan_id = mapped_column(String(36), ForeignKey('agent_operation_plans.id', ondelete='CASCADE'), nullable=False)
    sequence_no = mapped_column(Integer, nullable=False)
    action_type = mapped_column(String(16), nullable=False)
    arguments = mapped_column(JSON, nullable=False)
    depends_on = mapped_column(JSON, nullable=False)
    status = mapped_column(String(24), nullable=False)
    operation_id = mapped_column(String(36))
    resource_key = mapped_column(String(128), nullable=False)
    resource_name = mapped_column(String(128), nullable=False)
    error_code = mapped_column(String(64))
    result_summary = mapped_column(Text)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())
    finished_at = mapped_column(DateTime)


class OperationAudit(Base):
    __tablename__ = 'operation_audits'
    __table_args__ = (
        UniqueConstraint('operation_id', name='uq_operation_audit_operation'),
        UniqueConstraint('plan_item_id', name='uq_operation_audit_plan_item'),
        UniqueConstraint('run_id', 'tool_call_id', name='uq_operation_audit_tool'),
        Index('ix_operation_actor_created', 'actor_user_id', 'created_at'),
        Index('ix_operation_target_created', 'target_user_id', 'created_at'),
        Index('ix_operation_execution_updated', 'execution_status', 'updated_at'),
        Index('ix_operation_approval_expires', 'approval_status', 'expires_at'),
        Index('ix_operation_resource_created', 'resource_id', 'created_at'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'},
    )
    id = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    plan_item_id = mapped_column(String(36), ForeignKey('agent_operation_plan_items.id', name='fk_audit_plan_item', ondelete='SET NULL'))
    operation_id = mapped_column(String(36), nullable=False)
    run_id = mapped_column(String(36), ForeignKey('agent_runs.id', ondelete='SET NULL'))
    tool_call_id = mapped_column(String(64))
    actor_user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='SET NULL'))
    target_user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='SET NULL'))
    actor_name_snapshot = mapped_column(String(128))
    target_name_snapshot = mapped_column(String(128))
    source = mapped_column(String(16), nullable=False)
    active_target = mapped_column(String(64), unique=True)
    actor_role_snapshot = mapped_column(String(32))
    action_type = mapped_column(String(48), nullable=False)
    resource_type = mapped_column(String(32), nullable=False)
    resource_id = mapped_column(BIGINT(unsigned=True))
    resource_name = mapped_column(String(253))
    namespace_snapshot = mapped_column(String(128))
    request_payload = mapped_column(JSON, nullable=False)
    payload_hash = mapped_column(String(64), nullable=False)
    before_state = mapped_column(JSON)
    after_state = mapped_column(JSON)
    approval_status = mapped_column(String(20), nullable=False)
    approved_by_user_id = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='SET NULL'))
    approved_at = mapped_column(DateTime)
    decision_at = mapped_column(DateTime)
    expires_at = mapped_column(DateTime)
    execution_status = mapped_column(String(24), nullable=False)
    result_summary = mapped_column(Text)
    error_code = mapped_column(String(64))
    intent_committed_at = mapped_column(DateTime)
    started_at = mapped_column(DateTime)
    finished_at = mapped_column(DateTime)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())


class _AgentObservation:
    id = mapped_column(String(36), primary_key=True)
    run_id = mapped_column(String(36), ForeignKey('agent_runs.id', ondelete='CASCADE'), nullable=False)
    user_id = mapped_column(BIGINT(unsigned=True), nullable=False)
    stage_code = mapped_column(String(64), nullable=False)
    started_at = mapped_column(DateTime, nullable=False)
    finished_at = mapped_column(DateTime)
    duration_ms = mapped_column(BIGINT(unsigned=True))
    status = mapped_column(String(16), nullable=False)
    error_code = mapped_column(String(64))
    observation_id = mapped_column(String(64))


class AgentTraceStep(_AgentObservation, Base):
    __tablename__ = 'agent_trace_steps'
    event_id = mapped_column(String(64))
    error_detail = mapped_column(JSON(none_as_null=True))
    details = mapped_column(JSON(none_as_null=True), nullable=True)
    __table_args__ = (Index('ix_agent_steps_run_time', 'run_id', 'started_at', 'id'),
                      Index('ix_agent_steps_time', 'started_at'))
    parent_step_id = mapped_column(String(36))
    step_kind = mapped_column(String(24), nullable=False)
    tool_call_id = mapped_column(String(64))


class AgentModelCall(_AgentObservation, Base):
    __tablename__ = 'agent_model_calls'
    __table_args__ = (UniqueConstraint('logical_call_id', 'attempt_no', name='uq_agent_model_attempt'),
                      Index('ix_agent_calls_run_time', 'run_id', 'started_at', 'id'),
                      Index('ix_agent_calls_user_time', 'user_id', 'started_at'))
    step_id = mapped_column(String(36))
    logical_call_id = mapped_column(String(36), nullable=False)
    attempt_no = mapped_column(Integer, nullable=False)
    model_kind = mapped_column(String(16), nullable=False)
    model_name = mapped_column(String(128))
    provider = mapped_column(String(32))
    provider_request_id = mapped_column(String(128))
    input_tokens = mapped_column(BIGINT(unsigned=True))
    output_tokens = mapped_column(BIGINT(unsigned=True))
    total_tokens = mapped_column(BIGINT(unsigned=True))
    unit = mapped_column(String(24))
    quantity = mapped_column(BIGINT(unsigned=True))
    usage_source = mapped_column(String(32), nullable=False)
    usage_completeness = mapped_column(String(16), nullable=False)
