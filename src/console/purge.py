"""Deletes chats older than KEEP_DAYS, once a day, and the testers' keys that no chat uses any more.

Kept, whatever their age: the override report, the opt-outs taken back, and the whole of any chat in them, opt-outs
(so a STOP is never forgotten), chats with a write that is not settled, and chats that still wait for a person or that
a person has.
"""

import logging
from datetime import datetime, timedelta
from uuid import uuid4

from console import checked
from core import notes
from core.context import Context
from core.secrets import forget_keys

log = logging.getLogger("console")
OLD_CHATS = """SELECT c.id FROM conversation c WHERE c.created_at < %(cutoff)s
  AND NOT EXISTS (SELECT 1 FROM message m WHERE m.conversation_id = c.id AND m.created_at >= %(cutoff)s)
  AND NOT EXISTS (SELECT 1 FROM event e WHERE e.conversation_id = c.id AND e.at >= %(cutoff)s)
  AND (c.owner = 'bot' OR c.suppressed)
  AND NOT EXISTS (SELECT 1 FROM handoff h WHERE h.conversation_id = c.id AND h.closed_at IS NULL)
  AND NOT EXISTS (SELECT 1 FROM stop_override o WHERE o.conversation_id = c.id)
  AND NOT EXISTS (SELECT 1 FROM stop_undo u WHERE u.conversation_id = c.id)
  AND NOT EXISTS (SELECT 1 FROM tms_write w WHERE w.conversation_id = c.id
                  AND w.state IN ('prepared', 'sending', 'unknown', 'needs_human'))
  FOR UPDATE SKIP LOCKED"""


def ensure_scheduled(ctx: Context) -> None:
    """One purge job, ever. It is not moved if it is already there, or a restart would keep putting it off."""
    with ctx.db.tx() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7262)")  # two copies may start together
        if not conn.execute("SELECT 1 FROM job WHERE kind = 'purge' AND state <> 'done'").fetchone():
            conn.execute(
                "INSERT INTO job (id, kind, priority, run_at) VALUES (%s, 'purge', 9, %s)",
                (uuid4(), ctx.clock.now()),
            )


def purge(ctx: Context) -> datetime:
    """Returns when to run again."""
    now = ctx.clock.now()
    again = now + timedelta(days=1)
    try:
        checked.forget(now)
    except (OSError, ValueError, KeyError):  # a broken file must not stop the clean-up of the chats
        log.exception("the file with checked messages could not be cleaned")
    if ctx.settings.keep_days < 1:  # a wrong setting must not empty the database
        return again
    cutoff = now - timedelta(days=ctx.settings.keep_days)
    with ctx.db.tx(slow=True) as conn:
        ids = [r["id"] for r in conn.execute(OLD_CHATS, {"cutoff": cutoff})]
        if ids:
            conn.execute(
                """DELETE FROM job WHERE conversation_id = ANY(%(ids)s) OR write_id IN
                     (SELECT id FROM tms_write WHERE conversation_id = ANY(%(ids)s))""",
                {"ids": ids},
            )
            # Each table before the one it points to.
            for table in (
                "message_reading",
                "voice_call",
                "desk_note",
                "tms_write",
                "proposal",
                "message",
                "handoff",
                "event",
            ):
                conn.execute(f"DELETE FROM {table} WHERE conversation_id = ANY(%s)", (ids,))
            conn.execute("DELETE FROM conversation WHERE id = ANY(%s)", (ids,))
        conn.execute("DELETE FROM event WHERE conversation_id IS NULL AND at < %s", (cutoff,))
        # The call counter cleans up after a key at its next call. A key that is not used again has none
        conn.execute("DELETE FROM api_call WHERE called_at < %s", (now - timedelta(hours=1),))
        conn.execute(
            """DELETE FROM ndr_event e WHERE e.seen_at < %s
               AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ndr_event_id = e.id)""",
            (cutoff,),
        )
        forget_keys(conn, before=cutoff)
        if ids:
            notes.save(conn, "last_clean_up", str(len(ids)), now)
    log.info("clean-up: %d chats older than %d days deleted", len(ids), ctx.settings.keep_days)
    return again
