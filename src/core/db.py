"""Postgres. One helper: `with db.tx() as conn` is one transaction. Rows are dictionaries."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = Path(__file__).resolve().parents[2] / "db" / "schema.sql"
PING_S = 3
WAIT_S = 3  # for a free connection. After that the caller gets an error, and the page tries again
QUERY = "15s"  # the longest one query may take


class Database:
    def __init__(self, url: str, size: int = 12):
        self.url = url
        self.pool = ConnectionPool(
            url,
            min_size=1,
            max_size=size,
            open=False,
            timeout=WAIT_S,
            check=ConnectionPool.check_connection,  # the database may have closed it meanwhile
            configure=_limit,
            kwargs={"row_factory": dict_row},
        )

    def open(self) -> None:
        self.pool.open(wait=True, timeout=30)

    def close(self) -> None:
        self.pool.close()

    @contextmanager
    def tx(self, slow: bool = False) -> Iterator[psycopg.Connection]:
        """Commits at the end, rolls back on an error. Never call the TMS while this is open. `slow` is for work
        that may take minutes, such as a new index."""
        with self.pool.connection() as conn:
            if slow:
                conn.execute("SET LOCAL statement_timeout = 0")
            yield conn

    async def answers(self) -> bool:
        """For the health check: its own connection and no thread, so a full app does not look like a dead one."""
        try:
            async with (
                asyncio.timeout(PING_S),
                await psycopg.AsyncConnection.connect(self.url, connect_timeout=PING_S) as conn,
            ):
                await conn.execute("SELECT 1")
        except psycopg.Error, OSError, TimeoutError:
            return False
        return True

    def apply_schema(self) -> None:
        with self.tx(slow=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(7261)")  # two copies may start together
            conn.execute(SCHEMA.read_text())


def _limit(conn: psycopg.Connection) -> None:
    conn.execute(f"SET statement_timeout = '{QUERY}'")
    conn.commit()
