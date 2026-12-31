from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME

revision = '20261230_20'
down_revision = '20261229_19'
branch_labels = depends_on = None
fields = {
    'system_log_events': {
        'category': 16,
        'semantic_code': 96,
        'actor_name': 128,
        'resource_name': 255,
        'business': 0,
    },
    'system_alert_checks': {'measurement': 0},
    'system_alerts': {'trigger_details': 0, 'latest_details': 0},
}
table = 'system_alert_evaluations'


def upgrade():
    inspector = sa.inspect(op.get_bind())
    # Revision 19 builds the current metadata when installing an empty database.
    if not inspector.has_table(table):
        time_type = sa.DateTime().with_variant(DATETIME(fsp=6), 'mysql')
        op.create_table(
            table,
            sa.Column('id', sa.String(64), primary_key=True),
            sa.Column('created_at', time_type, nullable=False, index=True),
            sa.Column('finished_at', time_type),
            sa.Column('duration_ms', sa.Integer),
            sa.Column('state', sa.String(24)),
            sa.Column('results', sa.JSON),
            sa.Column('expected', sa.Integer),
        )
    for name, columns in fields.items():
        existing = {c['name'] for c in inspector.get_columns(name)}
        indexes = {i['name'] for i in inspector.get_indexes(name)}
        for key, length in columns.items():
            if key not in existing:
                op.add_column(name, sa.Column(key, sa.String(length) if length else sa.JSON()))
            index = f'ix_{name}_{key}'
            if length and index not in indexes:
                op.create_index(index, name, [key])


def downgrade():
    for name, columns in fields.items():
        for key, length in columns.items():
            if length:
                op.drop_index(f'ix_{name}_{key}', table_name=name)
            op.drop_column(name, key)
    op.drop_table(table)
