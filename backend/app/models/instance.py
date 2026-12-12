from datetime import datetime
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.mysql import BIGINT, INTEGER
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base


class Instance(Base):
    __tablename__ = 'instances'
    __table_args__ = (UniqueConstraint('user_id', 'name', name='uq_instances_user_name'),
                      Index('ix_instances_reconcile', 'creation_status', 'operation_status'),
                      {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'})
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id', ondelete='RESTRICT'), nullable=False, index=True)
    image_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey('container_images.id', ondelete='RESTRICT'), nullable=False)
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    ssh_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text('0'))
    ssh_capable_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text('0'))
    image_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    cpu_millicores: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    memory_mib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    storage_gib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    deployment_name: Mapped[str] = mapped_column(String(63), nullable=False, unique=True)
    pvc_name: Mapped[str] = mapped_column(String(63), nullable=False, unique=True)
    creation_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='provisioning')
    failure_code: Mapped[str | None] = mapped_column(String(64))
    desired_state: Mapped[str] = mapped_column(String(16), nullable=False, server_default='running')
    operation_status: Mapped[str] = mapped_column(String(24), nullable=False, server_default='idle')
    cleanup_action: Mapped[str | None] = mapped_column(String(24))
    provisioning_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    operation_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    operation_error_code: Mapped[str | None] = mapped_column(String(64))
    active_operation_id: Mapped[str | None] = mapped_column(String(36), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())
    image = relationship('ContainerImage')
