"""Add persistent lifecycle intent and cleanup state."""
from alembic import op
import sqlalchemy as sa

revision = '20261204_03'
down_revision = '20261203_02'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('instances', sa.Column('desired_state', sa.String(16), nullable=False, server_default='running'))
    op.add_column('instances', sa.Column('operation_status', sa.String(24), nullable=False, server_default='idle'))
    op.add_column('instances', sa.Column('cleanup_action', sa.String(24), nullable=True))
    op.add_column('instances', sa.Column('provisioning_started_at', sa.DateTime(), nullable=True))
    op.add_column('instances', sa.Column('operation_started_at', sa.DateTime(), nullable=True))
    op.add_column('instances', sa.Column('operation_error_code', sa.String(64), nullable=True))
    op.create_index('ix_instances_reconcile', 'instances', ['creation_status', 'operation_status'])
    op.execute("UPDATE instances SET operation_status='cleanup_pending', cleanup_action='creation_failure' WHERE creation_status='failed'")
    op.execute("UPDATE instances SET provisioning_started_at=created_at WHERE creation_status='provisioning'")


def downgrade():
    op.drop_index('ix_instances_reconcile', table_name='instances')
    for column in ('operation_error_code', 'operation_started_at', 'provisioning_started_at', 'cleanup_action', 'operation_status', 'desired_state'):
        op.drop_column('instances', column)
