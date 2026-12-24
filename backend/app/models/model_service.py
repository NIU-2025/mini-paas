"""Versioned personal model configuration. Credentials are stored only as ciphertext."""
from datetime import datetime
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base

ID = BIGINT(unsigned=True).with_variant(sa.Integer, 'sqlite')


class PersonalModelVersion(Base):
    __tablename__ = 'personal_model_versions'
    __table_args__ = (
        sa.UniqueConstraint('user_id', 'kind', 'version', name='uq_personal_model_version'),
        sa.Index('ix_personal_model_owner_kind', 'user_id', 'kind', 'revoked_at'),
        {'mysql_engine':'InnoDB', 'mysql_charset':'utf8mb4'},
    )
    id: Mapped[str] = mapped_column(sa.String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    kind: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    version: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    service_name: Mapped[str] = mapped_column(sa.String(128), nullable=False)
    protocol: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    endpoint: Mapped[str] = mapped_column(sa.String(1024), nullable=False)
    model_name: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    max_output_tokens: Mapped[int | None] = mapped_column(sa.Integer)
    credential_ciphertext: Mapped[str | None] = mapped_column(sa.Text)
    enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    revoked_at: Mapped[datetime | None] = mapped_column(sa.DateTime)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, default=datetime.utcnow)


class PersonalModelCurrent(Base):
    __tablename__ = 'personal_model_current'
    __table_args__ = ({'mysql_engine':'InnoDB', 'mysql_charset':'utf8mb4'},)
    user_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String(16), primary_key=True)
    version_id: Mapped[str | None] = mapped_column(sa.String(36), sa.ForeignKey('personal_model_versions.id', ondelete='SET NULL'))
    test_after: Mapped[datetime | None] = mapped_column(sa.DateTime)


class AgentModelBinding(Base):
    """Immutable references selected when an agent run starts; never contains keys."""
    __tablename__ = 'agent_model_bindings'
    __table_args__ = ({'mysql_engine':'InnoDB', 'mysql_charset':'utf8mb4'},)
    run_id: Mapped[str] = mapped_column(sa.String(36), sa.ForeignKey('agent_runs.id', ondelete='CASCADE'), primary_key=True)
    user_id: Mapped[int] = mapped_column(ID, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    llm_version_id: Mapped[str] = mapped_column(sa.String(36), sa.ForeignKey('personal_model_versions.id', ondelete='RESTRICT'), nullable=False)
    reranker_version_id: Mapped[str | None] = mapped_column(sa.String(36), sa.ForeignKey('personal_model_versions.id', ondelete='RESTRICT'))
