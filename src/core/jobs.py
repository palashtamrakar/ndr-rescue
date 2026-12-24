"""Timed work, saved in Postgres. Two copies of the app never run the same job."""

import logging
import threading
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection

from core.clock import Clock
from core.db import Database
from core.types import JobHandler

log = logging.getLogger("jobs")
LEASE = timedelta(seconds=90)  # a job must finish, or save its progress, within this time
MAX_TRIES = 6


def schedule(
    conn: Connection,
    kind: str,
    run_at: datetime,
    conversation_id: UUID | None = None,
    write_id: UUID | None = None,
    tenant_ref: str | None = None,
    priority: int = 5,
) -> bool:
    """Adds a job, or moves the one already waiting. A reminder that has run is never added again."""
    moved = conn.execute(
        """UPDATE job SET run_at = %s, priority = %s WHERE kind = %s AND state = 'waiting'
           AND conversation_id IS NOT DISTINCT FROM %s AND write_id IS NOT DISTINCT FROM %s
           AND tenant_ref IS NOT DISTINCT FROM %s""",
        (run_at, priority, kind, conversation_id, write_id, tenant_ref),
    ).rowcount
    if moved:
        return True
    if kind == "reminder":  # one row ever. A cancelled one may be used again, a finished one may not
        row = conn.execute(
            "SELECT id, state FROM job WHERE conversation_id = %s AND kind = 'reminder' FOR UPDATE",
            (conversation_id,),
        ).fetchone()
        if row:
            if row["state"] != "cancelled":
                return False
            conn.execute("UPDATE job SET state = 'waiting', run_at = %s WHERE id = %s", (run_at, row["id"]))
            return True
    return bool(
        conn.execute(
            """INSERT INTO job (id, conversation_id, write_id, tenant_ref, kind, priority, run_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
            (uuid4(), conversation_id, write_id, tenant_ref, kind, priority, run_at),
        ).rowcount
    )


def cancel(conn: Connection, conversation_id: UUID, kinds: tuple[str, ...]) -> int:
    return conn.execute(
        "UPDATE job SET state = 'cancelled' WHERE conversation_id = %s AND kind = ANY(%s) AND state = 'waiting'",
        (conversation_id, list(kinds)),
    ).rowcount


class Runner:
    def __init__(self, db: Database, clock: Clock, handlers: dict[str, JobHandler], threads: int = 3):
        self.db, self.clock, self.handlers, self.n = db, clock, handlers, threads
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self._threads = [
            threading.Thread(target=self._loop, name=f"job-{i}", daemon=True) for i in range(self.n)
        ]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=20)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_one()
            except Exception:
                log.exception("job loop")
                worked = False
            if not worked:
                self._stop.wait(0.5)

    def run_due(self, limit: int = 1000) -> int:
        """Tests: run everything that is due now, in order. Returns how many ran."""
        n = 0
        while n < limit and self.run_one():
            n += 1
        return n

    def run_one(self) -> bool:
        now = self.clock.now()
        with self.db.tx() as conn:
            job = conn.execute(
                """UPDATE job SET state = 'running', lease_until = %(lease)s, tries = tries + 1 WHERE id = (
                     SELECT id FROM job WHERE kind = ANY(%(kinds)s) AND (state = 'waiting' AND run_at <= %(now)s
                       OR state = 'running' AND lease_until < %(now)s)
                     ORDER BY priority, run_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *""",
                {"lease": now + LEASE, "now": now, "kinds": list(self.handlers)},
            ).fetchone()
        if not job:
            return False
        try:
            again = self.handlers[job["kind"]](job)
            state, run_at, tries = ("waiting", again, 0) if again else ("done", job["run_at"], job["tries"])
        except Exception:
            log.exception("job %s failed, try %d", job["kind"], job["tries"])
            wait = timedelta(seconds=min(300, 5 * 2 ** job["tries"]))
            state = "waiting" if job["tries"] < MAX_TRIES or job["conversation_id"] is None else "failed"
            run_at, tries = self.clock.now() + wait, job["tries"]
        with self.db.tx() as conn:  # only if nobody else took the job over meanwhile
            conn.execute(
                """UPDATE job SET state = %s, run_at = %s, tries = %s, lease_until = NULL
                   WHERE id = %s AND state = 'running' AND lease_until = %s""",
                (state, run_at, tries, job["id"], job["lease_until"]),
            )
        return True
