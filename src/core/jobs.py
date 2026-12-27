"""Timed work, saved in Postgres. Two copies of the app never run the same job."""

import logging
import threading
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.errors import UniqueViolation

from core import conversations, handoffs
from core.clock import Clock
from core.db import Database
from core.types import JobHandler

log = logging.getLogger("jobs")
LEASE = timedelta(seconds=90)  # a job must finish, or save its progress, within this time
MAX_TRIES = 6
STOP_JOBS = ("stop_popup", "opt_out_send", "opt_out_retry")  # a STOP is never given up
AT_ONCE = ("stop_popup",)  # these have a thread of their own, so that slow jobs do not hold them up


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
        self.beat: datetime | None = None  # when a thread last got through its round
        self._threads: list[threading.Thread] = []

    def start(self, stop_only: bool = False) -> None:
        """`stop_only`: jobs are switched off, but a STOP that waits for its pop-up must still be carried out."""
        kinds = [] if stop_only else [None] * self.n
        kinds.append(AT_ONCE)
        self.beat = self.clock.now()
        self._threads = [
            threading.Thread(target=self._loop, args=(only,), name=f"job-{i}", daemon=True)
            for i, only in enumerate(kinds)
        ]
        for t in self._threads:
            t.start()

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=20)

    def _loop(self, only: tuple[str, ...] | None = None) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_one(only)
                if only is None:
                    self.beat = self.clock.now()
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

    def run_one(self, only: tuple[str, ...] | None = None) -> bool:
        now, kinds = self.clock.now(), [k for k in self.handlers if only is None or k in only]
        with self.db.tx() as conn:
            job = conn.execute(
                """UPDATE job SET state = 'running', lease_until = %(lease)s, tries = tries + 1 WHERE id = (
                     SELECT id FROM job WHERE kind = ANY(%(kinds)s) AND (state = 'waiting' AND run_at <= %(now)s
                       OR state = 'running' AND lease_until < %(now)s)
                     ORDER BY priority, run_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *""",
                {"lease": now + LEASE, "now": now, "kinds": kinds},
            ).fetchone()
        if not job:
            return False
        try:
            again = self.handlers[job["kind"]](job)
            state, run_at, tries = ("waiting", again, 0) if again else ("done", job["run_at"], job["tries"])
        except Exception:
            log.exception("job %s failed, try %d", job["kind"], job["tries"])
            wait = timedelta(seconds=min(300, 5 * 2 ** job["tries"]))
            keep_on = job["conversation_id"] is None or job["kind"] in STOP_JOBS
            state = "waiting" if job["tries"] < MAX_TRIES or keep_on else "failed"
            run_at, tries = self.clock.now() + wait, job["tries"]
        with self.db.tx() as conn:  # only if nobody else took the job over meanwhile
            if state == "failed":
                conversations.lock(
                    conn, job["conversation_id"]
                )  # the chat first, then its jobs, as everywhere
            try:
                with conn.transaction():
                    saved = self._save(conn, job, state, run_at, tries)
            except UniqueViolation:  # a new one was planned while this one ran: it does the work for both
                saved = self._save(conn, job, "done", job["run_at"], job["tries"])
                conn.execute(
                    """UPDATE job SET run_at = least(run_at, %s) WHERE conversation_id = %s AND kind = %s
                       AND state = 'waiting' AND write_id IS NULL""",
                    (run_at, job["conversation_id"], job["kind"]),
                )
            if saved and state == "failed":
                log.error("ALERT job %s failed for good, chat %s", job["kind"], job["conversation_id"])
                _tell_the_desk(conn, job, self.clock.now())
        return True

    def _save(self, conn: Connection, job: dict, state: str, run_at: datetime, tries: int) -> int:
        return conn.execute(
            """UPDATE job SET state = %s, run_at = %s, tries = %s, lease_until = NULL
               WHERE id = %s AND state = 'running' AND lease_until = %s""",
            (state, run_at, tries, job["id"], job["lease_until"]),
        ).rowcount


def _tell_the_desk(conn: Connection, job: dict, now: datetime) -> None:
    """Nobody else will do this work now, so a person has to look at the chat."""
    cid, kind = job["conversation_id"], job["kind"]
    conv = conversations.get(conn, cid)
    settled = conv["phase"] in conversations.SETTLED and kind in (
        "first_contact",
        "reminder",
        "silent_handoff",
    )
    if conv["suppressed"] or conv["owner"] != "bot" or conv["phase"] == "NEEDS_DESK" or settled:
        return
    handoffs.open(conn, cid, "write_unknown" if conv["phase"] == "WRITING" else "bot_failed", now)
