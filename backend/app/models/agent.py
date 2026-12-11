from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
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
    error_code = mapped_column(String(64))
    error_message = mapped_column(Text)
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
    tool_call_id = mapped_column(String(64), index=True)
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
