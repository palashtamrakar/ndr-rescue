"""The override report for managers: every time an operator kept chatting after a STOP.

The rows are written by core in the same transaction as the override. Here they are only read, and a manager
may fill the two review fields. Managers also switch overriding on and off here. It starts off. Nothing in the console deletes a row or changes any other field.
"""

from uuid import UUID

from fastapi import HTTPException
from psycopg import Connection

from console import words
from console.auth import Session
from core import conversations
from core.context import Context


def switch(ctx: Context, session: Session, allowed: bool) -> dict:
    """A manager lets operators override a STOP, or forbids it. Every change is kept, with the name."""
    with ctx.db.tx() as conn:
        if conversations.override_allowed(conn) != allowed:
            conversations.allow_override(conn, allowed, session.actor, ctx.clock.now())
        return _switch(conn)


def _switch(conn: Connection) -> dict:
    row = conversations.override_switch(conn)
    if row is None:
        return {"allowed": False, "changed_by": None, "changed_at": None}
    by, at = words.person(row["changed_by"]), row["changed_at"].isoformat()
    return {"allowed": row["allowed"], "changed_by": by, "changed_at": at}


def unseen(conn: Connection) -> int:
    return conn.execute("SELECT count(*) AS n FROM stop_override WHERE reviewed_at IS NULL").fetchone()["n"]


def report(conn: Connection) -> dict:
    """Newest first. "Messages after" counts operator messages from this override to the chat's next one."""
    rows = conn.execute(
        """SELECT o.*, (SELECT count(*) FROM event m WHERE m.conversation_id = o.conversation_id
                  AND m.kind = 'operator_message' AND m.id > mark.id AND m.id < coalesce((SELECT min(n.id)
                    FROM event n WHERE n.conversation_id = o.conversation_id AND n.kind = 'stop_overridden'
                    AND n.id > mark.id), 9223372036854775807)) AS messages_after
           FROM stop_override o LEFT JOIN LATERAL (SELECT id FROM event e
             WHERE e.conversation_id = o.conversation_id AND e.kind = 'stop_overridden' AND e.at = o.override_at
             ORDER BY id LIMIT 1) mark ON true
           ORDER BY o.override_at DESC, mark.id DESC"""
    ).fetchall()
    when = lambda t: t.isoformat() if t else None
    return {
        "switch": _switch(conn),
        "unseen": sum(1 for r in rows if r["reviewed_at"] is None),
        "overrides": [
            {
                "id": str(r["id"]),
                "conversation_id": str(r["conversation_id"]),
                "awb": r["awb"],
                "test": r["mode"] != "live",
                "operator": words.person(r["operator"]),
                "stop_at": when(r["stop_at"]),
                "override_at": when(r["override_at"]),
                "messages_after": r["messages_after"],
                "reviewed_at": when(r["reviewed_at"]),
                "reviewed_by": words.person(r["reviewed_by"]) if r["reviewed_by"] else None,
            }
            for r in rows
        ],
    }


def mark_seen(ctx: Context, session: Session, override_id: UUID) -> dict:
    """Fills `reviewed_at` and `reviewed_by`, once. A second click keeps the first manager's mark."""
    with ctx.db.tx() as conn:
        conn.execute(
            "UPDATE stop_override SET reviewed_at = %s, reviewed_by = %s WHERE id = %s AND reviewed_at IS NULL",
            (ctx.clock.now(), session.actor, override_id),
        )
        row = conn.execute("SELECT reviewed_by FROM stop_override WHERE id = %s", (override_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such override.")
    return {"ok": True, "reviewed_by": words.person(row["reviewed_by"])}
