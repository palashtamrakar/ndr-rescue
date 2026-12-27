"""What is wrong with the app itself, for the people at the desk: work that failed for good, a STOP that the courier
system does not have, a refused key, and a poll that finds nothing new because it does not get through. Read from
saved rows only."""

from datetime import datetime, timedelta

from psycopg import Connection

from console import words
from core import notes
from core.context import Context

SHOWN = timedelta(days=1)  # how long a failed job stays on the page. Its chat stays with the desk
STOP_LATE = timedelta(days=1)
POLL_LATE = timedelta(minutes=10)
MOST = 5  # lines of one kind
JOB = {
    "first_contact": "the first message was not sent",
    "reminder": "the reminder was not sent",
    "silent_handoff": "a silent chat was not handed over",
    "finish_message": "a message from the customer has no answer",
    "recover_write": "a change was not checked with the courier system",
    "tell_result": "the customer was not told how a change ended",
}


def failed(conn: Connection, now: datetime) -> list[dict]:
    return conn.execute(
        """SELECT j.kind, c.id, c.awb FROM job j JOIN conversation c ON c.id = j.conversation_id
           WHERE j.state = 'failed' AND j.run_at > %s ORDER BY j.run_at DESC""",
        (now - SHOWN,),
    ).fetchall()


def last_poll(ctx: Context, conn: Connection) -> datetime | None:
    """None if this app does not look for new failed deliveries."""
    seen = notes.read(conn, "last_poll") if ctx.settings.poll_enabled else None
    return seen and seen["at"]


def trouble(ctx: Context, conn: Connection) -> list[dict]:
    now, lines = ctx.clock.now(), []
    poll = last_poll(ctx, conn)
    if poll and now - poll > POLL_LATE:
        text = f"No new failed deliveries were read from the courier system since {words.clock_time(poll)}."
        lines.append({"text": text, "chat": None})
    refused = conn.execute(
        "SELECT min(refused_at) AS at FROM tenant WHERE mode = 'live' AND refused_at IS NOT NULL AND (poll OR %s)",
        (not ctx.settings.poll_enabled,),
    ).fetchone()["at"]
    if refused:
        text = f"The courier system refuses our key since {words.clock_time(refused)}. Nothing can be booked. Tell the "
        lines.insert(0, {"text": text + "person who runs this app.", "chat": None})
    late = conn.execute(
        """SELECT c.id, c.awb, w.created_at FROM tms_write w JOIN conversation c ON c.id = w.conversation_id
           WHERE w.op = 'opt_out' AND w.state IN ('prepared','sending','unknown') AND w.created_at < %s
           ORDER BY w.created_at""",
        (now - STOP_LATE,),
    ).fetchall()
    for r in late[:MOST]:
        since = words.clock_time(r["created_at"])
        text = (
            f"{r['awb']}: the courier system still does not have the STOP from {since}. Tell them yourself."
        )
        lines.append({"text": text, "chat": str(r["id"])})
    for r in failed(conn, now)[:MOST]:
        text = f"{r['awb']}: {JOB.get(r['kind'], 'work for this chat failed')}."
        lines.append({"text": text, "chat": str(r["id"])})
    return lines
