from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261212_07'
down_revision = '20261211_06'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('agent_runs', sa.Column('graph_version', sa.String(64)))
    op.add_column('agent_runs', sa.Column('execution_epoch', mysql.BIGINT(), nullable=False, server_default='0'))
    op.add_column('agent_runs', sa.Column('lease_owner', sa.String(64)))
    op.add_column('agent_runs', sa.Column('lease_until', sa.DateTime()))
    op.add_column('agent_runs', sa.Column('approval_wait_started_at', sa.DateTime()))
    op.add_column('agent_runs', sa.Column('approval_wait_ms', mysql.BIGINT(), nullable=False, server_default='0'))
    op.add_column('agent_runs', sa.Column('trace_ids', sa.JSON()))
    op.add_column('instances', sa.Column('active_operation_id', sa.String(36)))
    op.create_index('ix_instances_active_operation_id', 'instances', ['active_operation_id'])
    op.add_column('agent_tool_executions', sa.Column('operation_id', sa.String(36)))
    op.create_index('ix_agent_tool_executions_operation_id', 'agent_tool_executions', ['operation_id'])
    op.create_table('operation_audits',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('operation_id', sa.String(36), nullable=False),
        sa.Column('run_id', sa.String(36), sa.ForeignKey('agent_runs.id', ondelete='SET NULL')),
        sa.Column('tool_call_id', sa.String(64)),
        sa.Column('actor_user_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('target_user_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('actor_name_snapshot', sa.String(128)), sa.Column('target_name_snapshot', sa.String(128)),
        sa.Column('source', sa.String(16), nullable=False), sa.Column('actor_role_snapshot', sa.String(32)),
        sa.Column('action_type', sa.String(16), nullable=False), sa.Column('resource_type', sa.String(32), nullable=False),
        sa.Column('resource_id', mysql.BIGINT(unsigned=True)), sa.Column('resource_name', sa.String(128)),
        sa.Column('namespace_snapshot', sa.String(128)), sa.Column('request_payload', sa.JSON(), nullable=False),
        sa.Column('payload_hash', sa.String(64), nullable=False), sa.Column('before_state', sa.JSON()),
        sa.Column('after_state', sa.JSON()), sa.Column('approval_status', sa.String(20), nullable=False),
        sa.Column('approved_by_user_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id', ondelete='SET NULL')),
        sa.Column('approved_at', sa.DateTime()), sa.Column('decision_at', sa.DateTime()), sa.Column('expires_at', sa.DateTime()),
        sa.Column('execution_status', sa.String(24), nullable=False), sa.Column('result_summary', sa.Text()),
        sa.Column('error_code', sa.String(64)), sa.Column('intent_committed_at', sa.DateTime()),
        sa.Column('started_at', sa.DateTime()), sa.Column('finished_at', sa.DateTime()),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('(UTC_TIMESTAMP())')),
        sa.UniqueConstraint('operation_id', name='uq_operation_audit_operation'),
        sa.UniqueConstraint('run_id', name='uq_operation_audit_run'),
        sa.UniqueConstraint('run_id', 'tool_call_id', name='uq_operation_audit_tool'),
        mysql_engine='InnoDB', mysql_charset='utf8mb4')
    for name, columns in [('ix_operation_actor_created', ['actor_user_id', 'created_at']),
                          ('ix_operation_target_created', ['target_user_id', 'created_at']),
                          ('ix_operation_execution_updated', ['execution_status', 'updated_at']),
                          ('ix_operation_approval_expires', ['approval_status', 'expires_at']),
                          ('ix_operation_resource_created', ['resource_id', 'created_at'])]:
        op.create_index(name, 'operation_audits', columns)


def downgrade():
    op.drop_table('operation_audits')
    op.drop_index('ix_agent_tool_executions_operation_id', table_name='agent_tool_executions')
    op.drop_column('agent_tool_executions', 'operation_id')
    op.drop_index('ix_instances_active_operation_id', table_name='instances')
    op.drop_column('instances', 'active_operation_id')
    for name in ('trace_ids', 'approval_wait_ms', 'approval_wait_started_at', 'lease_until',
                 'lease_owner', 'execution_epoch', 'graph_version'):
        op.drop_column('agent_runs', name)
