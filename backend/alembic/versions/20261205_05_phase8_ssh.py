"""Add SSH capability and instance opt-in without changing existing records."""
from alembic import op
import sqlalchemy as sa

revision = '20261205_05'
down_revision = '20261204_04'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('container_images', sa.Column('ssh_supported', sa.Boolean(), nullable=False, server_default=sa.text('0')))
    op.add_column('instances', sa.Column('ssh_enabled', sa.Boolean(), nullable=False, server_default=sa.text('0')))
    op.add_column('instances', sa.Column('ssh_capable_snapshot', sa.Boolean(), nullable=False, server_default=sa.text('0')))


def downgrade():
    connection = op.get_bind()
    if connection.execute(sa.text('SELECT 1 FROM instances WHERE ssh_enabled = 1 LIMIT 1')).first():
        raise RuntimeError('Cannot downgrade while SSH instances exist')
    op.drop_column('instances', 'ssh_capable_snapshot')
    op.drop_column('instances', 'ssh_enabled')
    op.drop_column('container_images', 'ssh_supported')
