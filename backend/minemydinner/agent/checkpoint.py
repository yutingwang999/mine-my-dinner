from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.store.postgres import PostgresStore
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def _open_pool(database_url: str) -> ConnectionPool:
    """A pool with the connection settings PostgresSaver and PostgresStore require."""
    pool = ConnectionPool(
        conninfo=database_url.replace("+psycopg", "", 1),
        max_size=5,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        open=False,
    )
    pool.open(wait=True)
    return pool


@contextmanager
def open_checkpointer(database_url: str) -> Iterator[PostgresSaver]:
    """A PostgresSaver on its own connection pool, closed when the block ends.

    `setup()` creates the checkpoint tables if they are missing and is safe to repeat.
    """
    pool = _open_pool(database_url)
    try:
        saver = PostgresSaver(pool)
        saver.setup()
        yield saver
    finally:
        pool.close()


@contextmanager
def open_store(database_url: str) -> Iterator[PostgresStore]:
    """A PostgresStore on its own connection pool, closed when the block ends.

    It holds the memory (dish notes and taste preferences). `setup()` creates the store
    tables if they are missing and is safe to repeat.
    """
    pool = _open_pool(database_url)
    try:
        store = PostgresStore(pool)
        store.setup()
        yield store
    finally:
        pool.close()
