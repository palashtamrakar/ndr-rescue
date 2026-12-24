"""Audio calls from the customer's chat page to the desk. The sound goes straight from one browser to the other,
encrypted. We only pass on the two connection texts (`offer` and `answer`), and keep who, when and how long.

These functions move the rows. Who may call or answer is decided in `core/conversations.py`, with the STOP rules."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection

from core import events

RING = timedelta(seconds=45)  # then nobody answered, and the chat goes to the desk
LOST = timedelta(seconds=20)  # a page that has been silent this long is gone
WATCH = timedelta(seconds=5)  # how often the `call_watch` job looks
HOURLY = 10  # calls one chat may start in an hour
MAX_TEXT = 40_000
SIDES = {"customer": "customer_seen_at", "operator": "operator_seen_at"}


def usable(text: str) -> bool:
    """An audio connection text, and nothing but audio."""
    return (
        text.startswith("v=0") and "m=audio" in text and "m=video" not in text and "m=application" not in text
    )


def current(conn: Connection, conversation_id: UUID) -> dict | None:
    """The call that is ringing or live in this chat."""
    return conn.execute(
        "SELECT * FROM voice_call WHERE conversation_id = %s AND state <> 'ended'", (conversation_id,)
    ).fetchone()


def get(conn: Connection, call_id: UUID) -> dict | None:
    return conn.execute("SELECT * FROM voice_call WHERE id = %s", (call_id,)).fetchone()


def ringing(conn: Connection, now: datetime) -> list[dict]:
    """Every call that rings now, longest first."""
    return conn.execute(
        """SELECT v.id, v.conversation_id, v.started_at, c.awb, c.owner, c.language, e.brand, e.customer_name
           FROM voice_call v JOIN conversation c ON c.id = v.conversation_id JOIN ndr_event e ON e.id = c.ndr_event_id
           WHERE v.state = 'ringing' AND v.customer_seen_at > %s ORDER BY v.started_at, v.id""",
        (now - LOST,),
    ).fetchall()


def started_lately(conn: Connection, conversation_id: UUID, now: datetime) -> int:
    return conn.execute(
        "SELECT count(*) AS n FROM voice_call WHERE conversation_id = %s AND started_at > %s",
        (conversation_id, now - timedelta(hours=1)),
    ).fetchone()["n"]


def ring(conn: Connection, conversation_id: UUID, offer: str, now: datetime) -> UUID:
    call_id = uuid4()
    conn.execute(
        """INSERT INTO voice_call (id, conversation_id, state, offer, started_at, customer_seen_at)
           VALUES (%s, %s, 'ringing', %s, %s, %s)""",
        (call_id, conversation_id, offer, now, now),
    )
    events.record(conn, "call_started", now, conversation_id, actor="customer")
    return call_id


def connect(conn: Connection, call: dict, answer: str, by: str, now: datetime) -> None:
    conn.execute(
        """UPDATE voice_call SET state = 'live', answer = %s, answered_by = %s, answered_at = %s, operator_seen_at = %s
           WHERE id = %s""",
        (answer, by, now, now, call["id"]),
    )
    events.record(conn, "call_answered", now, call["conversation_id"], actor=by)


def beat(conn: Connection, conversation_id: UUID, call_id: UUID, side: str, now: datetime) -> dict | None:
    """A page says it is still there, and gets the call as it is now. An ended call stays ended."""
    conn.execute(
        f"UPDATE voice_call SET {SIDES[side]} = %s WHERE id = %s AND conversation_id = %s AND state <> 'ended'",
        (now, call_id, conversation_id),
    )
    call = get(conn, call_id)
    return call if call and call["conversation_id"] == conversation_id else None


def end(
    conn: Connection,
    conversation_id: UUID,
    why: str,
    now: datetime,
    actor: str = "bot",
    call_id: UUID | None = None,
) -> bool:
    """Ends the open call, if there is one. The connection texts hold network addresses, so they go at once.
    `why` is customer, operator, missed, lost, failed, stop or handover."""
    row = conn.execute(
        """UPDATE voice_call SET state = 'ended', offer = NULL, answer = NULL, ended_at = %(now)s, ended_why = %(why)s
           WHERE conversation_id = %(chat)s AND state <> 'ended' AND (%(call)s::uuid IS NULL OR id = %(call)s)
           RETURNING answered_at""",
        {"now": now, "why": why, "chat": conversation_id, "call": call_id},
    ).fetchone()
    if row is None:
        return False
    talked = {"seconds": round((now - row["answered_at"]).total_seconds())} if row["answered_at"] else {}
    events.record(conn, "call_ended", now, conversation_id, actor=actor, why=why, **talked)
    return True


def over(call: dict, now: datetime) -> str | None:
    """Why this call must end now, or None: nobody answered, or one of the two pages is gone."""
    if call["state"] == "ringing":
        return "missed" if now >= min(call["started_at"] + RING, call["customer_seen_at"] + LOST) else None
    return "lost" if now >= min(call["customer_seen_at"], call["operator_seen_at"]) + LOST else None
