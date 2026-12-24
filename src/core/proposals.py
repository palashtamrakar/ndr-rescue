"""An action waiting for a yes. A changed or refused version never comes back: make a new one."""

from datetime import datetime
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from core import conversations


class WriteInProgress(Exception):
    """The current proposal is already being written. Settle that first."""


def create(
    conn: Connection, conversation_id: UUID, op: str, payload: dict, source: str, now: datetime
) -> dict:
    """Voids any older open version, saves the new one and makes it current."""
    conversations.lock(conn, conversation_id)
    if conn.execute(
        "SELECT 1 FROM proposal WHERE conversation_id = %s AND status = 'confirmed'", (conversation_id,)
    ).fetchone():
        raise WriteInProgress(str(conversation_id))
    conn.execute(
        "UPDATE proposal SET status = 'superseded' WHERE conversation_id = %s AND status = 'read_back'",
        (conversation_id,),
    )
    row = conn.execute(
        """INSERT INTO proposal (id, conversation_id, version, op, payload, source, status, created_at)
           VALUES (%s, %s, (SELECT coalesce(max(version), 0) + 1 FROM proposal WHERE conversation_id = %s),
                   %s, %s, %s, 'read_back', %s) RETURNING *""",
        (uuid4(), conversation_id, conversation_id, op, Jsonb(payload), source, now),
    ).fetchone()
    conversations.update(conn, conversation_id, current_proposal_id=row["id"])
    return row


def mark_read_back(conn: Connection, proposal_id: UUID, seq: int) -> None:
    """Saves which bot message read it back. A yes only counts if it came after that message."""
    conn.execute("UPDATE proposal SET readback_seq = %s WHERE id = %s", (seq, proposal_id))


def current(conn: Connection, conversation_id: UUID) -> dict | None:
    return conn.execute(
        """SELECT p.* FROM proposal p JOIN conversation c ON c.current_proposal_id = p.id
           WHERE c.id = %s AND p.status IN ('read_back','confirmed')""",
        (conversation_id,),
    ).fetchone()


def void_current(conn: Connection, conversation_id: UUID) -> None:
    """Drops the open proposal. One already being written is left alone."""
    conversations.lock(conn, conversation_id)
    n = conn.execute(
        "UPDATE proposal SET status = 'void' WHERE conversation_id = %s AND status = 'read_back'",
        (conversation_id,),
    ).rowcount
    if n:
        conversations.update(conn, conversation_id, current_proposal_id=None)
