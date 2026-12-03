"""Create user identity tables and initial roles.

Revision ID: 20261203_01
Revises:
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261203_01'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_0900_ai_ci'}
    op.create_table('users',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('username', sa.String(63), nullable=False, unique=True),
        sa.Column('email', sa.String(255), nullable=False, unique=True),
        sa.Column('password_hash', sa.String(255), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.Column('email_verified_at', sa.DateTime()),
        sa.Column('namespace_name', sa.String(63), nullable=False, unique=True),
        sa.Column('namespace_status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('token_version', mysql.INTEGER(unsigned=True), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        **options)
    op.create_table('roles',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('role_code', sa.String(32), nullable=False, unique=True),
        sa.Column('role_name', sa.String(64), nullable=False),
        sa.Column('description', sa.String(255)),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        **options)
    op.create_table('user_roles',
        sa.Column('user_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('role_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('roles.id', ondelete='CASCADE'), primary_key=True),
        **options)
    op.create_table('email_verification_codes',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('email', sa.String(255), nullable=False),
        sa.Column('purpose', sa.String(32), nullable=False),
        sa.Column('code_hash', sa.String(255), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('consumed_at', sa.DateTime()),
        sa.Column('attempts', mysql.INTEGER(unsigned=True), nullable=False, server_default='0'),
        sa.Column('request_ip', sa.String(45)),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        **options)
    op.create_index('ix_email_codes_email_purpose_created', 'email_verification_codes', ['email', 'purpose', 'created_at'])
    op.create_index('ix_email_codes_expires_at', 'email_verification_codes', ['expires_at'])
    # Idempotent seed when replayed against a role code already present.
    op.execute("INSERT INTO roles (role_code, role_name) VALUES ('admin', '管理员'), ('user', '普通用户') ON DUPLICATE KEY UPDATE role_code=role_code")


def downgrade():
    op.drop_table('email_verification_codes')
    op.drop_table('user_roles')
    op.drop_table('roles')
    op.drop_table('users')
