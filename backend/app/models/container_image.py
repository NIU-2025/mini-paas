from datetime import datetime
from sqlalchemy import Boolean, DateTime, JSON, String, func, text
from sqlalchemy.dialects.mysql import BIGINT
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class ContainerImage(Base):
    __tablename__ = 'container_images'
    __table_args__ = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    build_fingerprint: Mapped[str | None] = mapped_column(String(64), unique=True)
    image_digest: Mapped[str | None] = mapped_column(String(71))
    build_task_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True))
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    image_ref: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(String(500))
    image_pull_policy: Mapped[str] = mapped_column(String(16), nullable=False, server_default='IfNotPresent')
    startup_command: Mapped[list[str] | None] = mapped_column(JSON)
    startup_args: Mapped[list[str] | None] = mapped_column(JSON)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text('1'))
    ssh_supported: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text('0'))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())
