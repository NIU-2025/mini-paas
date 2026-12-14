from datetime import datetime, date

import sqlalchemy as sa
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utcnow():
    return datetime.utcnow()


ID = mysql.BIGINT(unsigned=True).with_variant(sa.Integer, 'sqlite')
TABLE_OPTIONS = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}


class KnowledgeDocument(Base):
    __tablename__ = 'knowledge_documents'
    __table_args__ = (
        sa.Index('ix_knowledge_period', 'report_period_start', 'report_period_end'),
        sa.Index('ix_knowledge_documents_owner_user_id', 'owner_user_id', 'deleted_at', 'status'),
        sa.Index('ix_knowledge_documents_deleted_at', 'deleted_at', 'status'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(sa.String(255))
    description: Mapped[str | None] = mapped_column(sa.String(1000))
    source_type: Mapped[str] = mapped_column(sa.String(16))
    document_type: Mapped[str] = mapped_column(sa.String(48))
    visibility_scope: Mapped[str] = mapped_column(sa.String(16))
    owner_user_id: Mapped[int | None] = mapped_column(ID, sa.ForeignKey('users.id'))
    current_version_id: Mapped[int | None] = mapped_column(ID)
    status: Mapped[str] = mapped_column(sa.String(20))
    created_by: Mapped[int | None] = mapped_column(ID, sa.ForeignKey('users.id'))
    report_run_id: Mapped[int | None] = mapped_column(ID, unique=True)
    report_period_start: Mapped[datetime | None] = mapped_column(sa.DateTime)
    report_period_end: Mapped[datetime | None] = mapped_column(sa.DateTime)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(sa.DateTime)


class KnowledgeVersion(Base):
    __tablename__ = 'knowledge_document_versions'
    __table_args__ = (
        sa.UniqueConstraint('document_id', 'version_number'),
        sa.UniqueConstraint('storage_key'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('knowledge_documents.id'))
    version_number: Mapped[int] = mapped_column(sa.Integer)
    status: Mapped[str] = mapped_column(sa.String(20))
    original_filename: Mapped[str] = mapped_column(sa.String(255))
    storage_key: Mapped[str] = mapped_column(sa.String(128))
    mime_type: Mapped[str] = mapped_column(sa.String(128))
    file_size: Mapped[int] = mapped_column(ID)
    content_sha256: Mapped[str] = mapped_column(sa.String(64))
    parser_name: Mapped[str] = mapped_column(sa.String(48))
    chunk_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    embedding_model: Mapped[str | None] = mapped_column(sa.String(255))
    embedding_dimension: Mapped[int | None] = mapped_column(sa.Integer)
    embedding_identity: Mapped[str | None] = mapped_column(sa.String(64))
    index_generation: Mapped[str | None] = mapped_column(sa.String(128))
    report_data: Mapped[dict | None] = mapped_column(sa.JSON)
    processing_metadata: Mapped[dict | None] = mapped_column(sa.JSON)
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_message: Mapped[str | None] = mapped_column(sa.String(512))
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    activated_at: Mapped[datetime | None] = mapped_column(sa.DateTime)


class KnowledgeChunk(Base):
    __tablename__ = 'knowledge_chunks'
    __table_args__ = (
        sa.UniqueConstraint('chunk_uid'),
        sa.UniqueConstraint('version_id', 'chunk_index'),
        sa.Index('ix_knowledge_chunks_document_id', 'document_id'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    chunk_uid: Mapped[str] = mapped_column(sa.String(36))
    document_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('knowledge_documents.id'))
    version_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('knowledge_document_versions.id'))
    chunk_index: Mapped[int] = mapped_column(sa.Integer)
    content: Mapped[str] = mapped_column(sa.Text)
    token_count: Mapped[int] = mapped_column(sa.Integer)
    source_locator: Mapped[dict] = mapped_column(sa.JSON)
    chunk_metadata: Mapped[dict] = mapped_column('metadata', sa.JSON)
    parse_status: Mapped[str] = mapped_column(sa.String(16))
    embedding_status: Mapped[str] = mapped_column(sa.String(16))
    index_status: Mapped[str] = mapped_column(sa.String(16))
    qdrant_point_id: Mapped[str] = mapped_column(sa.String(36))
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_message: Mapped[str | None] = mapped_column(sa.String(512))
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)


class KnowledgeJob(Base):
    __tablename__ = 'knowledge_ingestion_jobs'
    __table_args__ = (
        sa.Index('ix_knowledge_jobs_sync', 'sync_pending', 'next_attempt_at'),
        sa.UniqueConstraint('job_uid'),
        sa.Index('ix_knowledge_ingestion_jobs_status', 'status', 'next_attempt_at'),
        sa.Index('ix_knowledge_ingestion_jobs_lease_until', 'lease_until'),
        sa.Index('ix_knowledge_ingestion_jobs_document_id', 'document_id', 'id'),
        sa.Index('ix_knowledge_ingestion_jobs_version_id', 'version_id'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    job_uid: Mapped[str] = mapped_column(sa.String(36))
    document_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('knowledge_documents.id'))
    version_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('knowledge_document_versions.id'))
    job_type: Mapped[str] = mapped_column(sa.String(16))
    actor_id: Mapped[int | None] = mapped_column(ID)
    previous_version_id: Mapped[int | None] = mapped_column(ID)
    attempt_started_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    status: Mapped[str] = mapped_column(sa.String(20))
    current_step: Mapped[str] = mapped_column(sa.String(20))
    steps: Mapped[dict] = mapped_column(sa.JSON)
    sync_pending: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    progress_percent: Mapped[int] = mapped_column(sa.Integer, default=0)
    attempt_count: Mapped[int] = mapped_column(sa.Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(sa.Integer)
    lease_owner: Mapped[str | None] = mapped_column(sa.String(64))
    lease_until: Mapped[datetime | None] = mapped_column(sa.DateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    next_attempt_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_message: Mapped[str | None] = mapped_column(sa.String(512))
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime)


class KnowledgeIndex(Base):
    __tablename__ = 'knowledge_indexes'
    __table_args__ = (
        sa.UniqueConstraint('collection_name'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    collection_name: Mapped[str] = mapped_column(sa.String(128))
    identity: Mapped[str] = mapped_column(sa.String(64))
    ready: Mapped[bool] = mapped_column(sa.Boolean)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)


class DailySnapshot(Base):
    __tablename__ = 'knowledge_daily_snapshots'
    __table_args__ = (
        sa.UniqueConstraint('scope_type', 'scope_id', 'snapshot_date'),
        sa.Index('ix_knowledge_daily_snapshots_snapshot_date', 'snapshot_date', 'scope_id'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(sa.String(16))
    scope_id: Mapped[int] = mapped_column(ID)
    snapshot_date: Mapped[date] = mapped_column(sa.Date)
    period_start: Mapped[datetime] = mapped_column(sa.DateTime)
    period_end: Mapped[datetime] = mapped_column(sa.DateTime)
    status: Mapped[str] = mapped_column(sa.String(20))
    metrics_data: Mapped[dict] = mapped_column(sa.JSON)
    data_quality: Mapped[dict] = mapped_column(sa.JSON)
    schema_version: Mapped[int] = mapped_column(sa.Integer)
    collected_at: Mapped[datetime] = mapped_column(sa.DateTime)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow, onupdate=utcnow)


class ReportRun(Base):
    __tablename__ = 'knowledge_report_runs'
    __table_args__ = (
        sa.UniqueConstraint('report_type', 'scope_type', 'scope_id', 'period_start', 'period_end'),
        sa.Index('ix_knowledge_report_runs_status', 'status', 'next_attempt_at'),
        sa.Index('ix_knowledge_report_runs_lease_until', 'lease_until'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(sa.String(40))
    scope_type: Mapped[str] = mapped_column(sa.String(16))
    scope_id: Mapped[int] = mapped_column(ID)
    period_start: Mapped[datetime] = mapped_column(sa.DateTime)
    period_end: Mapped[datetime] = mapped_column(sa.DateTime)
    timezone: Mapped[str] = mapped_column(sa.String(48))
    status: Mapped[str] = mapped_column(sa.String(24))
    report_data: Mapped[dict | None] = mapped_column(sa.JSON)
    document_id: Mapped[int | None] = mapped_column(ID)
    version_id: Mapped[int | None] = mapped_column(ID)
    ingestion_job_id: Mapped[int | None] = mapped_column(ID)
    prompt_version: Mapped[str | None] = mapped_column(sa.String(64))
    model_name: Mapped[str | None] = mapped_column(sa.String(255))
    generation_attempt: Mapped[int] = mapped_column(sa.Integer)
    attempt_count: Mapped[int] = mapped_column(sa.Integer)
    max_attempts: Mapped[int] = mapped_column(sa.Integer)
    lease_owner: Mapped[str | None] = mapped_column(sa.String(64))
    lease_until: Mapped[datetime | None] = mapped_column(sa.DateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    next_attempt_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow, onupdate=utcnow)
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_message: Mapped[str | None] = mapped_column(sa.String(512))


class KnowledgeAudit(Base):
    __tablename__ = 'knowledge_audits'
    __table_args__ = (
        sa.Index('ix_knowledge_audits_document_id', 'document_id', 'created_at'),
        TABLE_OPTIONS,
    )
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    actor_id: Mapped[int | None] = mapped_column(ID)
    action: Mapped[str] = mapped_column(sa.String(48))
    document_id: Mapped[int | None] = mapped_column(ID)
    version_id: Mapped[int | None] = mapped_column(ID)
    report_run_id: Mapped[int | None] = mapped_column(ID)
    details: Mapped[dict | None] = mapped_column(sa.JSON)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
