"""Two database logins with different rights. Each container gets only its own login.

    user_tx(user_id)  API login. Row Level Security shows only the rows of this user.
    api_tx()          API login without a user: login, sign-up, and public template columns.
    tx()              Worker login: all jobs and credits, but no users table.
"""
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config

_pools: dict[str, ConnectionPool] = {}


def pool(setting: str) -> ConnectionPool:
    if setting not in _pools:
        _pools[setting] = ConnectionPool(
            config.required(setting), min_size=1, max_size=config.DB_POOL_MAX, timeout=10,
            kwargs={"row_factory": dict_row}, check=ConnectionPool.check_connection, open=True)
    return _pools[setting]


def api_tx():
    return pool("API_DATABASE_URL").connection()


def tx():
    return pool("WORKER_DATABASE_URL").connection()


@contextmanager
def user_tx(user_id: str):
    with api_tx() as conn:
        # "true" limits the setting to this transaction, so the next request cannot get it.
        conn.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))
        yield conn


def close() -> None:
    while _pools:
        _pools.popitem()[1].close()
