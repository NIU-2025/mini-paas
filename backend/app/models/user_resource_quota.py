from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.dialects.mysql import BIGINT, INTEGER
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base


class UserResourceQuota(Base):
    __tablename__ = 'user_resource_quotas'
    __table_args__ = (Index('ix_quota_sync_status_id', 'k8s_sync_status', 'id'),
                      CheckConstraint('cpu_quota_millicores > 0 AND memory_quota_mib > 0 AND storage_quota_gib > 0', name='ck_quota_positive'),
                      {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'})
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='RESTRICT'), nullable=False, unique=True)
    cpu_quota_millicores: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    memory_quota_mib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    storage_quota_gib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    cpu_allocated_millicores: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('0'))
    memory_allocated_mib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('0'))
    storage_allocated_gib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('0'))
    k8s_sync_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='pending')
    quota_version: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('1'))
    k8s_synced_version: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('0'))
    k8s_sync_error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())
    user = relationship('User')
