"""Durable image plans and immutable catalog identities."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261213_09'
down_revision = '20261212_08'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('image_build_tasks',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('created_by', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('creator', sa.String(128), nullable=False),
        sa.Column('source', sa.String(16), nullable=False),
        sa.Column('operation_id', sa.String(36), nullable=False, unique=True),
        sa.Column('build_spec', sa.JSON, nullable=False),
        sa.Column('resolved_spec', sa.JSON, nullable=False),
        sa.Column('build_fingerprint', sa.String(64), nullable=False),
        sa.Column('active_fingerprint', sa.String(64), unique=True),
        sa.Column('run_slot', sa.String(8), unique=True),
        sa.Column('target_image_ref', sa.String(512), nullable=False),
        sa.Column('image_digest', sa.String(71)),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('job_name', sa.String(63)),
        sa.Column('container_image_id', mysql.BIGINT(unsigned=True)),
        sa.Column('auto_enable', sa.Boolean, nullable=False),
        sa.Column('attempt_count', mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column('scan_result', sa.JSON),
        sa.Column('error_code', sa.String(64)),
        sa.Column('error_message', sa.String(500)),
        sa.Column('log_tail', sa.Text),
        sa.Column('created_at', sa.DateTime, nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.Column('started_at', sa.DateTime),
        sa.Column('finished_at', sa.DateTime),
        sa.Column('cleaned_at', sa.DateTime),
        mysql_engine='InnoDB', mysql_charset='utf8mb4')
    op.create_index('ix_build_state', 'image_build_tasks', ['status', 'id'])
    op.create_index('ix_build_fp', 'image_build_tasks', ['build_fingerprint'])
    op.add_column('container_images', sa.Column('build_fingerprint', sa.String(64)))
    op.add_column('container_images', sa.Column('image_digest', sa.String(71)))
    op.add_column('container_images', sa.Column('build_task_id', mysql.BIGINT(unsigned=True)))
    op.create_unique_constraint('uq_container_build_fp', 'container_images', ['build_fingerprint'])


def downgrade():
    op.drop_constraint('uq_container_build_fp', 'container_images', type_='unique')
    for name in ('build_task_id', 'image_digest', 'build_fingerprint'):
        op.drop_column('container_images', name)
    op.drop_table('image_build_tasks')
