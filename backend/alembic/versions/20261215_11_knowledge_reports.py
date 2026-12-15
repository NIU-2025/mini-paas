"""Knowledge retrieval, version operations and report scheduling."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261215_11'
down_revision = '20261214_10'
branch_labels = depends_on = None


def upgrade():
    options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    op.alter_column('knowledge_documents', 'created_by', existing_type=mysql.BIGINT(unsigned=True), nullable=True)
    op.add_column('knowledge_documents', sa.Column('report_run_id', mysql.BIGINT(unsigned=True)))
    op.create_unique_constraint('uq_knowledge_report_run', 'knowledge_documents', ['report_run_id'])
    for key in ('report_period_start', 'report_period_end'):
        op.add_column('knowledge_documents', sa.Column(key, sa.DateTime))
    op.create_index('ix_knowledge_period', 'knowledge_documents', ['report_period_start', 'report_period_end'])
    op.add_column('knowledge_document_versions', sa.Column('report_data', sa.JSON))
    op.add_column('knowledge_document_versions', sa.Column('embedding_identity', sa.String(64)))
    op.add_column('knowledge_document_versions', sa.Column('index_generation', sa.String(128)))
    for key in ('actor_id', 'previous_version_id'):
        op.add_column('knowledge_ingestion_jobs', sa.Column(key, mysql.BIGINT(unsigned=True)))
    op.add_column('knowledge_ingestion_jobs', sa.Column('attempt_started_at', sa.DateTime))
    op.create_table('knowledge_indexes',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('collection_name', sa.String(128), nullable=False),
        sa.Column('identity', sa.String(64), nullable=False),
        sa.Column('ready', sa.Boolean, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.UniqueConstraint('collection_name'),
        **options)
    op.create_table('knowledge_daily_snapshots',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('scope_type', sa.String(16), nullable=False),
        sa.Column('scope_id', mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column('snapshot_date', sa.Date, nullable=False),
        sa.Column('period_start', sa.DateTime, nullable=False),
        sa.Column('period_end', sa.DateTime, nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('metrics_data', sa.JSON, nullable=False),
        sa.Column('data_quality', sa.JSON, nullable=False),
        sa.Column('schema_version', sa.Integer, nullable=False),
        sa.Column('collected_at', sa.DateTime, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.UniqueConstraint('scope_type', 'scope_id', 'snapshot_date'),
        sa.Index('ix_knowledge_daily_snapshots_snapshot_date', 'snapshot_date', 'scope_id'),
        **options)
    op.create_table('knowledge_report_runs',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('report_type', sa.String(40), nullable=False),
        sa.Column('scope_type', sa.String(16), nullable=False),
        sa.Column('scope_id', mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column('period_start', sa.DateTime, nullable=False),
        sa.Column('period_end', sa.DateTime, nullable=False),
        sa.Column('timezone', sa.String(48), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('report_data', sa.JSON),
        sa.Column('document_id', mysql.BIGINT(unsigned=True)),
        sa.Column('version_id', mysql.BIGINT(unsigned=True)),
        sa.Column('ingestion_job_id', mysql.BIGINT(unsigned=True)),
        sa.Column('prompt_version', sa.String(64)),
        sa.Column('model_name', sa.String(255)),
        sa.Column('generation_attempt', sa.Integer, nullable=False),
        sa.Column('attempt_count', sa.Integer, nullable=False),
        sa.Column('max_attempts', sa.Integer, nullable=False),
        sa.Column('lease_owner', sa.String(64)),
        sa.Column('lease_until', sa.DateTime),
        sa.Column('heartbeat_at', sa.DateTime),
        sa.Column('next_attempt_at', sa.DateTime, nullable=False),
        sa.Column('started_at', sa.DateTime),
        sa.Column('finished_at', sa.DateTime),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('error_message', sa.String(512)),
        sa.UniqueConstraint('report_type', 'scope_type', 'scope_id', 'period_start', 'period_end'),
        sa.Index('ix_knowledge_report_runs_status', 'status', 'next_attempt_at'),
        sa.Index('ix_knowledge_report_runs_lease_until', 'lease_until'),
        **options)
    op.create_table('knowledge_audits',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('actor_id', mysql.BIGINT(unsigned=True)),
        sa.Column('action', sa.String(48), nullable=False),
        sa.Column('document_id', mysql.BIGINT(unsigned=True)),
        sa.Column('version_id', mysql.BIGINT(unsigned=True)),
        sa.Column('report_run_id', mysql.BIGINT(unsigned=True)),
        sa.Column('details', sa.JSON),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Index('ix_knowledge_audits_document_id', 'document_id', 'created_at'),
        **options)

def downgrade():
    if op.get_bind().scalar(sa.text('SELECT COUNT(*) FROM knowledge_report_runs')):
        raise RuntimeError('Archive report data and restore the previous backup before downgrade')
    for table in ('knowledge_audits', 'knowledge_report_runs', 'knowledge_daily_snapshots', 'knowledge_indexes'):
        op.drop_table(table)
    for key in ('actor_id', 'previous_version_id', 'attempt_started_at'):
        op.drop_column('knowledge_ingestion_jobs', key)
    for key in ('embedding_identity', 'index_generation', 'report_data'):
        op.drop_column('knowledge_document_versions', key)
    op.drop_index('ix_knowledge_period', table_name='knowledge_documents')
    for key in ('report_run_id', 'report_period_start', 'report_period_end'):
        op.drop_column('knowledge_documents', key)
    op.alter_column('knowledge_documents', 'created_by', existing_type=mysql.BIGINT(unsigned=True), nullable=False)
