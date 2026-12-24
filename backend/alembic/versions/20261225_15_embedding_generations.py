"""Platform vector generations and durable per-version build checkpoints."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import BIGINT

revision = '20261225_15'
down_revision = '20261224_14'
branch_labels = depends_on = None
ID = BIGINT(unsigned=True).with_variant(sa.Integer, 'sqlite')
options = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4')


def upgrade():
    def field(name, dtype, **kw):
        return sa.Column(name, dtype, nullable=False, **kw)

    def generation_key(name, **kw):
        return sa.Column(name, ID, sa.ForeignKey('embedding_generations.id'), **kw)

    op.create_table('embedding_generations',
        field('id', ID, primary_key=True, autoincrement=True),
        field('request_id', sa.String(36), unique=True), field('actor_id', ID), sa.Column('source_id', ID),
        field('collection', sa.String(128), unique=True), field('marker', sa.String(36)),
        field('mode', sa.String(16)), field('endpoint', sa.String(1024)), field('model', sa.String(255)),
        field('revision', sa.String(128)), field('dimensions', sa.Integer), sa.Column('chunk_limit', sa.Integer),
        field('identity', sa.String(64)), sa.Column('credential', sa.Text), field('key_version', sa.Integer),
        field('status', sa.String(24)), field('owned', sa.Boolean),
        *(field(name, sa.Integer) for name in ('documents','chunks','done_docs','done_chunks','failures','attempts')),
        sa.Column('error', sa.String(512)), field('next_at', sa.DateTime), field('created_at', sa.DateTime),
        sa.Column('started_at', sa.DateTime), sa.Column('finished_at', sa.DateTime),
        sa.Column('frozen_at', sa.DateTime),
        sa.Column('cleanup_after', sa.DateTime), sa.Column('cleanup_state', sa.String(24)), **options)
    op.create_index('ix_generation_cleanup', 'embedding_generations', ['status','cleanup_after'])
    control = op.create_table('embedding_control', field('id', sa.Integer, primary_key=True, autoincrement=False),
        generation_key('active_id'), generation_key('job_id'), field('frozen', sa.Boolean),
        field('cancel', sa.Boolean), sa.Column('test_after', sa.DateTime), **options)
    op.bulk_insert(control, [dict(id=1, frozen=False, cancel=False)])
    op.create_table('embedding_build_versions', generation_key('generation_id', primary_key=True),
        field('version_id', ID, primary_key=True), field('document_id', ID),
        field('original_count', sa.Integer), field('expected', sa.Integer), field('cursor', sa.Integer),
        field('current', sa.Boolean), field('split', sa.Boolean), field('complete', sa.Boolean), **options)
    op.create_table('embedding_staged_chunks', generation_key('generation_id', primary_key=True),
        field('version_id', ID, primary_key=True), field('chunk_index', sa.Integer, primary_key=True),
        field('chunk_uid', sa.String(36)), field('content', sa.Text), field('token_count', sa.Integer),
        field('source_locator', sa.JSON), field('chunk_metadata', sa.JSON), **options)


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM embedding_control WHERE active_id IS NOT NULL OR job_id IS NOT NULL")).first():
        raise RuntimeError('Export the active index and stop migration workers before a manual downgrade')
    for table in ('embedding_staged_chunks','embedding_build_versions','embedding_control','embedding_generations'):
        op.drop_table(table)
