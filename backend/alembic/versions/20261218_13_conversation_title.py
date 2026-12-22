from alembic import op
import sqlalchemy as sa

revision = '20261218_13'
down_revision = '20261217_12'
branch_labels = depends_on = None


def upgrade():
    op.add_column('agent_conversations', sa.Column('title_state', sa.String(16), nullable=False, server_default='manual'))


def downgrade():
    op.drop_column('agent_conversations', 'title_state')
