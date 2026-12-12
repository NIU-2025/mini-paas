from alembic import op
import sqlalchemy as sa

revision = '20261212_08'
down_revision = '20261212_07'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('agent_runs', sa.Column('checkpoint_deleted_at', sa.DateTime()))
    op.create_index('ix_agent_runs_checkpoint_deleted_at', 'agent_runs', ['checkpoint_deleted_at'])


def downgrade():
    op.drop_index('ix_agent_runs_checkpoint_deleted_at', table_name='agent_runs')
    op.drop_column('agent_runs', 'checkpoint_deleted_at')
