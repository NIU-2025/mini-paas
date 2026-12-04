from datetime import datetime
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, func
from sqlalchemy.dialects.mysql import BIGINT, INTEGER
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base


class InstanceResourceAllocation(Base):
    __tablename__ = 'instance_resource_allocations'
    __table_args__ = (CheckConstraint('cpu_millicores > 0 AND memory_mib > 0 AND storage_gib > 0', name='ck_allocation_positive'),
                      {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'})
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    instance_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey('instances.id', ondelete='RESTRICT'), nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey('user_resource_quotas.user_id', ondelete='RESTRICT'), nullable=False, index=True)
    cpu_millicores: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    memory_mib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    storage_gib: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    instance = relationship('Instance')
    quota = relationship('UserResourceQuota')
