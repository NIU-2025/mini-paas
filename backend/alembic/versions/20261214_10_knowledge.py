"""Versioned knowledge documents and leased ingestion jobs."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261214_10'
down_revision = '20261213_09'
branch_labels = None
depends_on = None


def upgrade():
    options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}
    op.create_table('knowledge_documents',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('title', sa.String(255), nullable=False),
        sa.Column('description', sa.String(1000)),
        sa.Column('source_type', sa.String(16), nullable=False),
        sa.Column('document_type', sa.String(48), nullable=False),
        sa.Column('visibility_scope', sa.String(16), nullable=False),
        sa.Column('owner_user_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id')),
        sa.Column('current_version_id', mysql.BIGINT(unsigned=True)),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('created_by', mysql.BIGINT(unsigned=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('updated_at', sa.DateTime, nullable=False),
        sa.Column('deleted_at', sa.DateTime),
        sa.Index('ix_knowledge_documents_owner_user_id', 'owner_user_id', 'deleted_at', 'status'),
        sa.Index('ix_knowledge_documents_deleted_at', 'deleted_at', 'status'),
        **options)
    op.create_table('knowledge_document_versions',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('document_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('knowledge_documents.id'), nullable=False),
        sa.Column('version_number', sa.Integer, nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('original_filename', sa.String(255), nullable=False),
        sa.Column('storage_key', sa.String(128), nullable=False),
        sa.Column('mime_type', sa.String(128), nullable=False),
        sa.Column('file_size', mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column('content_sha256', sa.String(64), nullable=False),
        sa.Column('parser_name', sa.String(48), nullable=False),
        sa.Column('chunk_count', sa.Integer, nullable=False),
        sa.Column('embedding_model', sa.String(255)),
        sa.Column('embedding_dimension', sa.Integer),
        sa.Column('processing_metadata', sa.JSON),
        sa.Column('error_code', sa.String(64)),
        sa.Column('error_message', sa.String(512)),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('activated_at', sa.DateTime),
        sa.UniqueConstraint('document_id', 'version_number'),
        sa.UniqueConstraint('storage_key'),
        **options)
    op.create_table('knowledge_chunks',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('chunk_uid', sa.String(36), nullable=False),
        sa.Column('document_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('knowledge_documents.id'), nullable=False),
        sa.Column('version_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('knowledge_document_versions.id'), nullable=False),
        sa.Column('chunk_index', sa.Integer, nullable=False),
        sa.Column('content', sa.Text, nullable=False),
        sa.Column('token_count', sa.Integer, nullable=False),
        sa.Column('source_locator', sa.JSON, nullable=False),
        sa.Column('metadata', sa.JSON, nullable=False),
        sa.Column('parse_status', sa.String(16), nullable=False),
        sa.Column('embedding_status', sa.String(16), nullable=False),
        sa.Column('index_status', sa.String(16), nullable=False),
        sa.Column('qdrant_point_id', sa.String(36), nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('error_message', sa.String(512)),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.UniqueConstraint('chunk_uid'),
        sa.UniqueConstraint('version_id', 'chunk_index'),
        sa.Index('ix_knowledge_chunks_document_id', 'document_id'),
        **options)
    op.create_table('knowledge_ingestion_jobs',
        sa.Column('id', mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column('job_uid', sa.String(36), nullable=False),
        sa.Column('document_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('knowledge_documents.id'), nullable=False),
        sa.Column('version_id', mysql.BIGINT(unsigned=True), sa.ForeignKey('knowledge_document_versions.id'), nullable=False),
        sa.Column('job_type', sa.String(16), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('current_step', sa.String(20), nullable=False),
        sa.Column('steps', sa.JSON, nullable=False),
        sa.Column('sync_pending', sa.Boolean, nullable=False),
        sa.Column('progress_percent', sa.Integer, nullable=False),
        sa.Column('attempt_count', sa.Integer, nullable=False),
        sa.Column('max_attempts', sa.Integer, nullable=False),
        sa.Column('lease_owner', sa.String(64)),
        sa.Column('lease_until', sa.DateTime),
        sa.Column('heartbeat_at', sa.DateTime),
        sa.Column('next_attempt_at', sa.DateTime, nullable=False),
        sa.Column('error_code', sa.String(64)),
        sa.Column('error_message', sa.String(512)),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.Column('started_at', sa.DateTime),
        sa.Column('finished_at', sa.DateTime),
        sa.UniqueConstraint('job_uid'),
        sa.Index('ix_knowledge_jobs_sync', 'sync_pending', 'next_attempt_at'),
        sa.Index('ix_knowledge_ingestion_jobs_status', 'status', 'next_attempt_at'),
        sa.Index('ix_knowledge_ingestion_jobs_lease_until', 'lease_until'),
        sa.Index('ix_knowledge_ingestion_jobs_document_id', 'document_id', 'id'),
        sa.Index('ix_knowledge_ingestion_jobs_version_id', 'version_id'),
        **options)


def downgrade():
    op.drop_table('knowledge_ingestion_jobs')
    op.drop_table('knowledge_chunks')
    op.drop_table('knowledge_document_versions')
    op.drop_table('knowledge_documents')
