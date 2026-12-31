from app.services.system_logs import observe as observe_event
from contextlib import asynccontextmanager
from hashlib import sha256

from app.core.config import settings


def checkpoint_conninfo():
    from psycopg.conninfo import make_conninfo
    if not settings.checkpoint_db_password:
        raise ValueError('checkpoint database password is required')
    return make_conninfo(host=settings.checkpoint_db_host, port=settings.checkpoint_db_port,
                         dbname=settings.checkpoint_db_name, user=settings.checkpoint_db_user,
                         password=settings.checkpoint_db_password,
                         connect_timeout=settings.checkpoint_db_connect_timeout_seconds)


@observe_event('agent', 'postgresql', success='succeeded')
async def migrate_checkpoints():
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    async with AsyncPostgresSaver.from_conn_string(checkpoint_conninfo()) as saver:
        await saver.setup()


async def check_checkpoint(saver):
    """Check the installed migration version and read access without modifying schema."""
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    async with saver.conn.connection() as connection:
        async with connection.cursor() as cursor:
            await cursor.execute('SELECT MAX(v) AS version FROM checkpoint_migrations')
            row = await cursor.fetchone()
            if row is None or row['version'] is None or row['version'] < len(AsyncPostgresSaver.MIGRATIONS) - 1:
                raise RuntimeError('checkpoint migrations incomplete')
            for table in ('checkpoints', 'checkpoint_blobs', 'checkpoint_writes'):
                await cursor.execute(f'SELECT 1 FROM {table} LIMIT 0')


@asynccontextmanager
async def thread_lock(thread_id):
    from psycopg import AsyncConnection
    key = int.from_bytes(sha256(thread_id.encode('utf-8')).digest()[:8], 'big', signed=True)
    connection = await AsyncConnection.connect(checkpoint_conninfo(), autocommit=True)
    locked = False
    try:
        cursor = await connection.execute('SELECT pg_try_advisory_lock(%s)', (key,))
        row = await cursor.fetchone()
        locked = bool(row and row[0])
        yield locked
    finally:
        try:
            if locked:
                await connection.execute('SELECT pg_advisory_unlock(%s)', (key,))
        finally:
            await connection.close()


@asynccontextmanager
async def checkpoint_pool():
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool
    pool = AsyncConnectionPool(conninfo=checkpoint_conninfo(), open=False,
        min_size=settings.checkpoint_db_pool_min_size, max_size=settings.checkpoint_db_pool_max_size,
        kwargs={'autocommit': True, 'prepare_threshold': 0, 'row_factory': dict_row})
    try:
        await pool.open()
        await pool.wait(timeout=settings.checkpoint_db_connect_timeout_seconds)
        yield AsyncPostgresSaver(pool)
    finally:
        await pool.close()
