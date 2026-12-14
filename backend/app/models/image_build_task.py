from sqlalchemy import Boolean, DateTime, ForeignKey, Index, JSON, String, Text, func
from sqlalchemy.dialects.mysql import BIGINT
from sqlalchemy.orm import mapped_column

from app.db.base import Base


class ImageBuildTask(Base):
    __tablename__ = 'image_build_tasks'
    __table_args__ = (
        Index('ix_build_state', 'status', 'id'),
        Index('ix_build_fp', 'build_fingerprint'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'},
    )
    id = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    created_by = mapped_column(BIGINT(unsigned=True), ForeignKey('users.id'), nullable=False)
    creator = mapped_column(String(128), nullable=False)
    source = mapped_column(String(16), nullable=False)
    operation_id = mapped_column(String(36), nullable=False, unique=True)
    build_spec = mapped_column(JSON, nullable=False)
    resolved_spec = mapped_column(JSON, nullable=False)
    build_fingerprint = mapped_column(String(64), nullable=False)
    # Unique only while a fingerprint is reserved. MySQL permits multiple NULLs.
    active_fingerprint = mapped_column(String(64), unique=True)
    run_slot = mapped_column(String(8), unique=True)
    target_image_ref = mapped_column(String(512), nullable=False)
    image_digest = mapped_column(String(71))
    status = mapped_column(String(24), nullable=False)
    job_name = mapped_column(String(63))
    container_image_id = mapped_column(BIGINT(unsigned=True))
    auto_enable = mapped_column(Boolean, nullable=False)
    attempt_count = mapped_column(BIGINT(unsigned=True), default=0, nullable=False)
    scan_result = mapped_column(JSON)
    error_code = mapped_column(String(64))
    error_message = mapped_column(String(500))
    log_tail = mapped_column(Text)
    created_at = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    started_at = mapped_column(DateTime)
    finished_at = mapped_column(DateTime)
    cleaned_at = mapped_column(DateTime)
