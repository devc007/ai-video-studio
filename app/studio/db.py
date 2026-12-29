from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            config.required("DATABASE_URL"),
            min_size=1,
            max_size=config.DB_POOL_MAX,
            timeout=10,
            kwargs={"row_factory": dict_row},
            check=ConnectionPool.check_connection,
            open=True,
        )
    return _pool


def tx():
    """One transaction: commit at the end of the block, or roll back on an error."""
    return pool().connection()


def close() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None
