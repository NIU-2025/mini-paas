from alembic import op
import sqlalchemy as sa

revision = '20261226_16'
down_revision = '20261225_15'
branch_labels = depends_on = None


def upgrade():
    for field, length, size in [('action_type', 16, 48), ('resource_name', 128, 253)]:
        op.alter_column('operation_audits', field, existing_type=sa.String(length),
                        type_=sa.String(size), existing_nullable=field != 'action_type')
    for table, key in [('agent_tool_executions', 'attempt_key'), ('operation_audits', 'active_target')]:
        op.add_column(table, sa.Column(key, sa.String(64), nullable=True))
        op.create_unique_constraint('uq_' + key, table, [key])


def downgrade():
    # Never truncate retained resource identities or actions on rollback.
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM operation_audits WHERE CHAR_LENGTH(action_type)>16 OR CHAR_LENGTH(resource_name)>128')):
        raise RuntimeError('Retained operations require the expanded columns')
    for table, key in [('agent_tool_executions', 'attempt_key'), ('operation_audits', 'active_target')]:
        op.drop_constraint('uq_' + key, table, type_='unique')
        op.drop_column(table, key)
    for field, length, size in [('action_type', 16, 48), ('resource_name', 128, 253)]:
        op.alter_column('operation_audits', field, existing_type=sa.String(size),
                        type_=sa.String(length), existing_nullable=field != 'action_type')
