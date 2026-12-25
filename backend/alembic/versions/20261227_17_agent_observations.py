from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT, DATETIME

revision = '20261227_17'
down_revision = '20261226_16'
branch_labels = depends_on = None


def common():
    return [
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('run_id', sa.String(36), sa.ForeignKey('agent_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('user_id', BIGINT(unsigned=True), nullable=False),
        sa.Column('stage_code', sa.String(64), nullable=False),
        sa.Column('started_at', DATETIME(fsp=6), nullable=False),
        sa.Column('finished_at', DATETIME(fsp=6)),
        sa.Column('duration_ms', BIGINT(unsigned=True)),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('observation_id', sa.String(64)),
    ]


def upgrade():
    op.add_column('agent_runs', sa.Column('accounting_version', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('agent_runs', sa.Column('accounting_incomplete', sa.Boolean(), nullable=False, server_default='0'))
    op.create_table('agent_trace_steps', *common(), sa.Column('parent_step_id', sa.String(36)),
                    sa.Column('step_kind', sa.String(24), nullable=False), sa.Column('tool_call_id', sa.String(64)))
    op.create_index('ix_agent_steps_run_time', 'agent_trace_steps', ['run_id', 'started_at', 'id'])
    op.create_index('ix_agent_steps_time', 'agent_trace_steps', ['started_at'])
    op.create_table('agent_model_calls', *common(), sa.Column('step_id', sa.String(36)),
                    sa.Column('logical_call_id', sa.String(36), nullable=False),
                    sa.Column('attempt_no', sa.Integer(), nullable=False),
                    sa.Column('model_kind', sa.String(16), nullable=False), sa.Column('model_name', sa.String(128)),
                    sa.Column('provider', sa.String(32)), sa.Column('provider_request_id', sa.String(128)),
                    *(sa.Column(k, BIGINT(unsigned=True)) for k in ('input_tokens','output_tokens','total_tokens','quantity')),
                    sa.Column('unit', sa.String(24)), sa.Column('usage_source', sa.String(32), nullable=False),
                    sa.Column('usage_completeness', sa.String(16), nullable=False),
                    sa.UniqueConstraint('logical_call_id', 'attempt_no', name='uq_agent_model_attempt'))
    op.create_index('ix_agent_calls_run_time', 'agent_model_calls', ['run_id', 'started_at', 'id'])
    op.create_index('ix_agent_calls_user_time', 'agent_model_calls', ['user_id', 'started_at'])


def downgrade():
    op.drop_table('agent_model_calls')
    op.drop_table('agent_trace_steps')
    op.drop_column('agent_runs', 'accounting_version')
    op.drop_column('agent_runs', 'accounting_incomplete')

