"""The database pool: nobody waits long, and a dead connection is never handed out."""

import time
from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import PoolTimeout

from core.db import Database


@pytest.fixture
def small(database):
    db = Database(database.url, size=2)
    db.open()
    yield db
    db.close()


def test_a_full_pool_says_so_quickly(small):
    began = time.monotonic()
    with small.tx(), small.tx(), pytest.raises(PoolTimeout), small.tx():
        pass
    assert time.monotonic() - began < 5


def test_a_dead_connection_is_replaced(small, database):
    with small.tx() as a, small.tx() as b:
        pids = [c.info.backend_pid for c in (a, b)]
    with database.tx() as conn:
        for pid in pids:
            conn.execute("SELECT pg_terminate_backend(%s)", (pid,))
    time.sleep(0.2)
    for _ in range(3):
        with small.tx() as conn:
            assert conn.execute("SELECT 1 AS one").fetchone()["one"] == 1


def test_a_query_may_not_run_for_ever(small, monkeypatch):
    limit = lambda conn: conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"]
    with small.tx() as conn:
        assert limit(conn) == "15s"
    with small.tx(slow=True) as conn:  # a new index on a big table, or the daily clean-up
        assert limit(conn) == "0"
    with small.tx() as conn:
        assert limit(conn) == "15s"
        conn.execute("SET LOCAL statement_timeout = 50")
        with pytest.raises(psycopg.errors.QueryCanceled):
            conn.execute("SELECT pg_sleep(2)")
        conn.rollback()


@pytest.mark.parametrize(
    "search",
    ["ndr_event WHERE phone_hash = 'x'", f"message_reading WHERE conversation_id = '{uuid4()}'"],
)
def test_an_open_page_does_not_read_whole_tables(db, search):
    """Every open chat asks these again every few seconds."""
    with db.tx() as conn:
        conn.execute("SET LOCAL enable_seqscan = off")  # the test tables are tiny
        plan = str(conn.execute(f"EXPLAIN SELECT * FROM {search}").fetchall())
    assert "Index" in plan and "Seq Scan" not in plan
