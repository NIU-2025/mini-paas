from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = '20261224_14'
down_revision = '20261218_13'
branch_labels = depends_on = None


def upgrade():
    ident = mysql.BIGINT(unsigned=True)
    op.create_table('personal_model_versions',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('user_id', ident, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('kind', sa.String(16), nullable=False),
        sa.Column('version', sa.Integer, nullable=False),
        sa.Column('service_name', sa.String(128), nullable=False),
        sa.Column('protocol', sa.String(32), nullable=False),
        sa.Column('endpoint', sa.String(1024), nullable=False),
        sa.Column('model_name', sa.String(255), nullable=False),
        sa.Column('max_output_tokens', sa.Integer),
        sa.Column('credential_ciphertext', sa.Text),
        sa.Column('enabled', sa.Boolean, nullable=False),
        sa.Column('revoked_at', sa.DateTime),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.UniqueConstraint('user_id', 'kind', 'version', name='uq_personal_model_version'),
        mysql_engine='InnoDB', mysql_charset='utf8mb4')
    op.create_index('ix_personal_model_owner_kind', 'personal_model_versions', ['user_id','kind','revoked_at'])
    op.create_table('personal_model_current',
        sa.Column('user_id', ident, sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('kind', sa.String(16), primary_key=True),
        sa.Column('version_id', sa.String(36), sa.ForeignKey('personal_model_versions.id', ondelete='SET NULL')),
        sa.Column('test_after', sa.DateTime),
        mysql_engine='InnoDB', mysql_charset='utf8mb4')
    op.create_table('agent_model_bindings',
        sa.Column('run_id', sa.String(36), sa.ForeignKey('agent_runs.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('user_id', ident, sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('llm_version_id', sa.String(36), sa.ForeignKey('personal_model_versions.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('reranker_version_id', sa.String(36), sa.ForeignKey('personal_model_versions.id', ondelete='RESTRICT')),
        mysql_engine='InnoDB', mysql_charset='utf8mb4')


def downgrade():
    op.drop_table('agent_model_bindings')
    op.drop_table('personal_model_current')
    op.drop_index('ix_personal_model_owner_kind', table_name='personal_model_versions')
    op.drop_table('personal_model_versions')
