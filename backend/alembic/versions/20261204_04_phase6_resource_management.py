"""Add user quota and backfill allocations without altering existing workloads."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261204_04'
down_revision = '20261204_03'
branch_labels = None
depends_on = None


def upgrade():
    opts = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_0900_ai_ci'}
    uint = mysql.INTEGER(unsigned=True)
    big = mysql.BIGINT(unsigned=True)
    op.create_table('user_resource_quotas',
        sa.Column('id', big, primary_key=True, autoincrement=True),
        sa.Column('user_id', big, sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('cpu_quota_millicores', uint, nullable=False), sa.Column('memory_quota_mib', uint, nullable=False),
        sa.Column('storage_quota_gib', uint, nullable=False),
        sa.Column('cpu_allocated_millicores', uint, nullable=False, server_default='0'),
        sa.Column('memory_allocated_mib', uint, nullable=False, server_default='0'),
        sa.Column('storage_allocated_gib', uint, nullable=False, server_default='0'),
        sa.Column('k8s_sync_status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('quota_version', uint, nullable=False, server_default='1'),
        sa.Column('k8s_synced_version', uint, nullable=False, server_default='0'),
        sa.Column('k8s_sync_error_code', sa.String(64)),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.CheckConstraint('cpu_quota_millicores > 0 AND memory_quota_mib > 0 AND storage_quota_gib > 0', name='ck_quota_positive'), **opts)
    op.create_index('ix_quota_sync_status_id', 'user_resource_quotas', ['k8s_sync_status', 'id'])
    op.create_table('instance_resource_allocations',
        sa.Column('id', big, primary_key=True, autoincrement=True),
        sa.Column('instance_id', big, sa.ForeignKey('instances.id', ondelete='RESTRICT'), nullable=False, unique=True),
        sa.Column('user_id', big, sa.ForeignKey('user_resource_quotas.user_id', ondelete='RESTRICT'), nullable=False),
        sa.Column('cpu_millicores', uint, nullable=False), sa.Column('memory_mib', uint, nullable=False),
        sa.Column('storage_gib', uint, nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.CheckConstraint('cpu_millicores > 0 AND memory_mib > 0 AND storage_gib > 0', name='ck_allocation_positive'), **opts)
    op.create_index('ix_instance_resource_allocations_user_id', 'instance_resource_allocations', ['user_id'])
    op.execute("INSERT INTO user_resource_quotas (user_id,cpu_quota_millicores,memory_quota_mib,storage_quota_gib) SELECT id,2000,2048,20 FROM users")
    op.execute("INSERT INTO instance_resource_allocations (instance_id,user_id,cpu_millicores,memory_mib,storage_gib) "
               "SELECT id,user_id,cpu_millicores,memory_mib,storage_gib FROM instances WHERE creation_status IN ('provisioning','created') "
               "OR operation_status IN ('deleting','cleanup_pending') OR cleanup_action IS NOT NULL")
    op.execute("UPDATE user_resource_quotas q LEFT JOIN (SELECT user_id, SUM(cpu_millicores) cpu, SUM(memory_mib) memory, "
               "SUM(storage_gib) storage FROM instance_resource_allocations GROUP BY user_id) a ON a.user_id=q.user_id "
               "SET q.cpu_allocated_millicores=COALESCE(a.cpu,0), q.memory_allocated_mib=COALESCE(a.memory,0), "
               "q.storage_allocated_gib=COALESCE(a.storage,0)")
    op.execute("UPDATE user_resource_quotas SET k8s_sync_status='error', k8s_sync_error_code='existing_allocations_exceed_default' "
               "WHERE cpu_allocated_millicores>cpu_quota_millicores OR memory_allocated_mib>memory_quota_mib OR storage_allocated_gib>storage_quota_gib")


def downgrade():
    op.drop_table('instance_resource_allocations')
    op.drop_table('user_resource_quotas')
