from datetime import datetime
from sqlalchemy import DateTime, Index, String, func, text
from sqlalchemy.dialects.mysql import BIGINT, INTEGER
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class EmailVerificationCode(Base):
    __tablename__ = 'email_verification_codes'
    __table_args__ = (
        Index('ix_email_codes_email_purpose_created', 'email', 'purpose', 'created_at'),
        Index('ix_email_codes_expires_at', 'expires_at'),
        {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'},
    )
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('0'))
    request_ip: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
