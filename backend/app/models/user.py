from datetime import datetime
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Table, func, text
from sqlalchemy.dialects.mysql import BIGINT, INTEGER
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base

user_roles = Table(
    'user_roles', Base.metadata,
    Column('user_id', BIGINT(unsigned=True), ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
    Column('role_id', BIGINT(unsigned=True), ForeignKey('roles.id', ondelete='CASCADE'), primary_key=True),
    mysql_engine='InnoDB', mysql_charset='utf8mb4',
)


class User(Base):
    __tablename__ = 'users'
    __table_args__ = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(63), nullable=False, unique=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='active')
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    namespace_name: Mapped[str] = mapped_column(String(63), nullable=False, unique=True)
    namespace_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default='pending')
    token_version: Mapped[int] = mapped_column(INTEGER(unsigned=True), nullable=False, server_default=text('0'))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.utc_timestamp(), onupdate=func.utc_timestamp())
    roles = relationship('Role', secondary=user_roles, back_populates='users')
