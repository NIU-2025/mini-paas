from alembic import op
import sqlalchemy as sa
from app.models.system_logs import tables

revision = '20261229_19'
down_revision = '20261228_18'
branch_labels = depends_on = None


def upgrade():
    for table in tables:
        table.create(op.get_bind(), checkfirst=True)
    for name, kind in [('event_id', sa.String(64)), ('error_detail', sa.JSON())]:
        op.add_column('agent_trace_steps', sa.Column(name, kind))
    for name in ('failure_step_id', 'failure_event_id', 'health_status'):
        op.add_column('agent_runs', sa.Column(name, sa.String(64)))


def downgrade():
    for name in ('failure_step_id', 'failure_event_id', 'health_status'):
        op.drop_column('agent_runs', name)
    for name in ('event_id', 'error_detail'):
        op.drop_column('agent_trace_steps', name)
    for table in reversed(tables):
        table.drop(op.get_bind(), checkfirst=True)
