"""Persist multi-operation plans without rewriting historical audits."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT

revision = '20261217_12'
down_revision = '20261215_11'
branch_labels = depends_on = None


def timestamps():
    return (sa.Column('created_at', sa.DateTime, nullable=False, server_default=sa.func.utc_timestamp()),
            sa.Column('updated_at', sa.DateTime, nullable=False, server_default=sa.func.utc_timestamp()),
            sa.Column('finished_at', sa.DateTime))


def upgrade():
    options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    op.create_table('agent_operation_plans',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('run_id', sa.String(36), sa.ForeignKey('agent_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', BIGINT(unsigned=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('total_items', sa.Integer, nullable=False),
        *timestamps(), sa.UniqueConstraint('run_id', name='uq_agent_plan_run'), **options)
    op.create_index('ix_agent_plan_status_updated', 'agent_operation_plans', ['status', 'updated_at'])
    op.create_table('agent_operation_plan_items',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('plan_id', sa.String(36), sa.ForeignKey('agent_operation_plans.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sequence_no', sa.Integer, nullable=False),
        sa.Column('action_type', sa.String(16), nullable=False),
        sa.Column('arguments', sa.JSON, nullable=False),
        sa.Column('depends_on', sa.JSON, nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('operation_id', sa.String(36)),
        sa.Column('resource_key', sa.String(128), nullable=False),
        sa.Column('resource_name', sa.String(128), nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('result_summary', sa.Text),
        *timestamps(), sa.UniqueConstraint('plan_id', 'sequence_no', name='uq_agent_plan_sequence'),
        sa.UniqueConstraint('operation_id', name='uq_agent_plan_operation'), **options)
    op.add_column('operation_audits', sa.Column('plan_item_id', sa.String(36)))
    op.create_unique_constraint('uq_operation_audit_plan_item', 'operation_audits', ['plan_item_id'])
    op.create_foreign_key('fk_audit_plan_item', 'operation_audits', 'agent_operation_plan_items',
                          ['plan_item_id'], ['id'], ondelete='SET NULL')
    # uq_operation_audit_tool retains the leading run_id index for its foreign key.
    op.drop_constraint('uq_operation_audit_run', 'operation_audits', type_='unique')


def downgrade():
    # Fail before destructive DDL if plans exist. Never discard plan history to restore uniqueness.
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM agent_operation_plans')):
        raise RuntimeError('Cannot downgrade with operation plans. Restore a pre-upgrade backup.')
    op.create_unique_constraint('uq_operation_audit_run', 'operation_audits', ['run_id'])
    op.drop_constraint('fk_audit_plan_item', 'operation_audits', type_='foreignkey')
    op.drop_constraint('uq_operation_audit_plan_item', 'operation_audits', type_='unique')
    op.drop_column('operation_audits', 'plan_item_id')
    op.drop_table('agent_operation_plan_items')
    op.drop_table('agent_operation_plans')
