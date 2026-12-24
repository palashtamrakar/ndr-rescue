"""Postgres. One helper: `with db.tx() as conn` is one transaction. Rows are dictionaries."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = Path(__file__).resolve().parents[2] / "db" / "schema.sql"


class Database:
    def __init__(self, url: str, size: int = 12):
        self.pool = ConnectionPool(
            url, min_size=1, max_size=size, open=False, kwargs={"row_factory": dict_row}
        )

    def open(self) -> None:
        self.pool.open(wait=True, timeout=30)

    def close(self) -> None:
        self.pool.close()

    @contextmanager
    def tx(self) -> Iterator[psycopg.Connection]:
        """Commits at the end, rolls back on an error. Never call the TMS while this is open."""
        with self.pool.connection() as conn:
            yield conn

    def apply_schema(self) -> None:
        with self.tx() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(7261)")  # two copies may start together
            conn.execute(SCHEMA.read_text())
