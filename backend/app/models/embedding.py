"""The singleton coordinates writers. A generation row also owns its durable build job."""
from datetime import datetime
import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.models.knowledge import ID, TABLE_OPTIONS, utcnow


class Generation(Base):
    __tablename__ = 'embedding_generations'
    __table_args__ = (sa.Index('ix_generation_cleanup', 'status', 'cleanup_after'), TABLE_OPTIONS)
    id: Mapped[int] = mapped_column(ID, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(sa.String(36), unique=True)
    actor_id: Mapped[int] = mapped_column(ID)
    source_id: Mapped[int | None] = mapped_column(ID)
    collection: Mapped[str] = mapped_column(sa.String(128), unique=True)
    marker: Mapped[str] = mapped_column(sa.String(36))
    mode: Mapped[str] = mapped_column(sa.String(16))
    endpoint: Mapped[str] = mapped_column(sa.String(1024))
    model: Mapped[str] = mapped_column(sa.String(255))
    revision: Mapped[str] = mapped_column(sa.String(128))
    dimensions: Mapped[int] = mapped_column(sa.Integer)
    chunk_limit: Mapped[int | None] = mapped_column(sa.Integer)
    identity: Mapped[str] = mapped_column(sa.String(64))
    credential: Mapped[str | None] = mapped_column(sa.Text)
    key_version: Mapped[int] = mapped_column(sa.Integer, default=1)
    status: Mapped[str] = mapped_column(sa.String(24))
    documents: Mapped[int] = mapped_column(sa.Integer, default=0)
    chunks: Mapped[int] = mapped_column(sa.Integer, default=0)
    done_docs: Mapped[int] = mapped_column(sa.Integer, default=0)
    done_chunks: Mapped[int] = mapped_column(sa.Integer, default=0)
    failures: Mapped[int] = mapped_column(sa.Integer, default=0)
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    error: Mapped[str | None] = mapped_column(sa.String(512))
    next_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    frozen_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    cleanup_after: Mapped[datetime | None] = mapped_column(sa.DateTime)
    cleanup_state: Mapped[str | None] = mapped_column(sa.String(24))
    owned: Mapped[bool] = mapped_column(sa.Boolean, default=False)


class IndexControl(Base):
    __tablename__ = 'embedding_control'
    __table_args__ = TABLE_OPTIONS
    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=False)
    active_id: Mapped[int | None] = mapped_column(ID, sa.ForeignKey('embedding_generations.id'))
    job_id: Mapped[int | None] = mapped_column(ID, sa.ForeignKey('embedding_generations.id'))
    frozen: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    cancel: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    test_after: Mapped[datetime | None] = mapped_column(sa.DateTime)


class BuildVersion(Base):
    __tablename__ = 'embedding_build_versions'
    __table_args__ = TABLE_OPTIONS
    generation_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('embedding_generations.id'), primary_key=True)
    version_id: Mapped[int] = mapped_column(ID, primary_key=True)
    document_id: Mapped[int] = mapped_column(ID)
    original_count: Mapped[int] = mapped_column(sa.Integer)
    expected: Mapped[int] = mapped_column(sa.Integer)
    cursor: Mapped[int] = mapped_column(sa.Integer, default=0)
    current: Mapped[bool] = mapped_column(sa.Boolean)
    split: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    complete: Mapped[bool] = mapped_column(sa.Boolean, default=False)


class StagedChunk(Base):
    __tablename__ = 'embedding_staged_chunks'
    __table_args__ = TABLE_OPTIONS
    generation_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('embedding_generations.id'), primary_key=True)
    version_id: Mapped[int] = mapped_column(ID, primary_key=True)
    chunk_index: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    chunk_uid: Mapped[str] = mapped_column(sa.String(36))
    content: Mapped[str] = mapped_column(sa.Text)
    token_count: Mapped[int] = mapped_column(sa.Integer)
    source_locator: Mapped[dict] = mapped_column(sa.JSON)
    chunk_metadata: Mapped[dict] = mapped_column(sa.JSON)
