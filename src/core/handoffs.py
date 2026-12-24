"""Handing a chat to the desk. One open handoff per chat."""

from datetime import datetime
from uuid import UUID, uuid4

from psycopg import Connection

from core import events, jobs
from core.types import DESK_REASONS


def open(conn: Connection, conversation_id: UUID, reason: str, now: datetime) -> None:
    """Moves the chat to NEEDS_DESK and stops its reminders. A second call only changes the reason."""
    if reason not in DESK_REASONS:
        raise ValueError(f"unknown desk reason {reason}")
    conn.execute(
        "UPDATE conversation SET phase = 'NEEDS_DESK', desk_reason = %s WHERE id = %s AND NOT suppressed",
        (reason, conversation_id),
    )
    jobs.cancel(conn, conversation_id, ("reminder", "silent_handoff"))
    changed = conn.execute(
        "UPDATE handoff SET reason = %s WHERE conversation_id = %s AND closed_at IS NULL AND reason <> %s",
        (reason, conversation_id, reason),
    ).rowcount
    added = conn.execute(
        """INSERT INTO handoff (id, conversation_id, reason, created_at) VALUES (%s, %s, %s, %s)
           ON CONFLICT (conversation_id) WHERE closed_at IS NULL DO NOTHING""",
        (uuid4(), conversation_id, reason, now),
    ).rowcount
    if changed or added:
        events.record(conn, "handed_to_desk", now, conversation_id, reason=reason)


def take(conn: Connection, conversation_id: UUID, by: str, now: datetime) -> None:
    conn.execute(
        """UPDATE handoff SET taken_at = coalesce(taken_at, %s), taken_by = %s
           WHERE conversation_id = %s AND closed_at IS NULL""",
        (now, by, conversation_id),
    )


def close(conn: Connection, conversation_id: UUID, now: datetime) -> None:
    conn.execute(
        "UPDATE handoff SET closed_at = %s WHERE conversation_id = %s AND closed_at IS NULL",
        (now, conversation_id),
    )
