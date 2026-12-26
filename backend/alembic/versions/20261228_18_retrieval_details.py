from alembic import op
import sqlalchemy as sa

revision = '20261228_18'
down_revision = '20261227_17'
branch_labels = depends_on = None


def upgrade():
    op.add_column('agent_trace_steps', sa.Column('details', sa.JSON(), nullable=True))


def downgrade():
    op.drop_column('agent_trace_steps', 'details')
