from alembic import op
from app.evaluation.tables import tables

revision = "20261231_21"
down_revision = "20261230_20"


def upgrade():
    for model in tables:
        model.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    conn = op.get_bind()
    for model in tables:
        if conn.execute(model.__table__.select().limit(1)).first():
            raise RuntimeError("评测表非空，禁止删除历史数据")
    for model in reversed(tables):
        model.__table__.drop(conn)
