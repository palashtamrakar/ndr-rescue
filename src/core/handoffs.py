"""Handing a chat to the desk. One open handoff per chat."""

from datetime import datetime
from uuid import UUID, uuid4

from psycopg import Connection

from core import events, jobs

# The most urgent first. While a case is open, a later reason never hides a more urgent one. "asked_human" stays above
# every reason where the bot may go on: who asked for a person must not get the bot back.
STAYS = ("stop_check", "serious", "call_first")  # a change made by the desk does not settle these
RANK = ("stop_check", "serious", "write_unknown", "asked_human", "reopened", "write_rejected", "change_after_booking", "costly_return",
        "action_not_allowed", "fixed_no_slot", "bot_failed", "not_found", "unclear", "call_first", "no_reply")  # fmt: skip


def open(
    conn: Connection,
    conversation_id: UUID,
    reason: str,
    now: datetime,
    about: str | None = None,
    solved: str | None = None,
) -> None:
    """Moves the chat to NEEDS_DESK and stops its reminders. The case shows its most urgent reason, and every reason is
    saved as an event. `about` says more, such as "fraud". `solved` is a reason that this one takes the place of,
    or "all" for every one that a change by the desk settles."""
    if reason not in RANK:
        raise ValueError(f"unknown desk reason {reason}")
    new, before = reason, [r for r in reasons(conn, conversation_id) if not _settles(solved, r)]
    known = new in before and not about
    reason = min((*before, new), key=RANK.index)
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
    if added or changed or not known:
        more = {k: v for k, v in (("about", about), ("solved", solved)) if v}
        more["case"] = str(_case(conn, conversation_id)["id"])
        events.record(conn, "handed_to_desk", now, conversation_id, reason=new, **more)


def reasons(conn: Connection, conversation_id: UUID) -> list[str]:
    """Every reason of the open case, the most urgent first. Empty if there is no case."""
    return reasons_of(conn, [conversation_id]).get(conversation_id, [])


def reasons_of(conn: Connection, conversation_ids: list[UUID]) -> dict[UUID, list[str]]:
    """The same for several chats at once. A chat with no case is left out."""
    found: dict[UUID, set] = {}
    for r in conn.execute(
        """SELECT h.conversation_id AS id, h.reason AS shown, e.detail FROM handoff h
           LEFT JOIN event e ON e.conversation_id = h.conversation_id AND e.kind = 'handed_to_desk'
             AND e.detail->>'case' = h.id::text
           WHERE h.conversation_id = ANY(%s) AND h.closed_at IS NULL ORDER BY e.id""",
        (conversation_ids,),
    ):
        said, case = r["detail"] or {}, found.setdefault(r["id"], set())
        case -= {x for x in case if _settles(said.get("solved"), x)}
        case.add(said.get("reason", r["shown"]))
    return {cid: sorted(case, key=RANK.index) for cid, case in found.items()}


def _settles(solved: str | None, reason: str) -> bool:
    return reason == solved or solved == "all" and reason not in STAYS


def about(conn: Connection, conversation_id: UUID, reason: str) -> str | None:
    """What was said last about this reason of the open case."""
    row = conn.execute(
        """SELECT e.detail->>'about' AS about FROM event e JOIN handoff h ON h.id::text = e.detail->>'case'
           WHERE h.conversation_id = %s AND h.closed_at IS NULL AND e.conversation_id = h.conversation_id
             AND e.kind = 'handed_to_desk' AND e.detail->>'reason' = %s AND e.detail ? 'about'
           ORDER BY e.id DESC LIMIT 1""",
        (conversation_id, reason),
    ).fetchone()
    return row and row["about"]


def _case(conn: Connection, conversation_id: UUID) -> dict | None:
    return conn.execute(
        "SELECT * FROM handoff WHERE conversation_id = %s AND closed_at IS NULL", (conversation_id,)
    ).fetchone()


def take(conn: Connection, conversation_id: UUID, by: str, now: datetime) -> None:
    conn.execute(
        """UPDATE handoff SET taken_at = coalesce(taken_at, %s), taken_by = %s
           WHERE conversation_id = %s AND closed_at IS NULL""",
        (now, by, conversation_id),
    )


def let_go(conn: Connection, conversation_id: UUID) -> None:
    """Nobody has the open case any more. When it was first taken stays saved, for the numbers."""
    conn.execute(
        "UPDATE handoff SET taken_by = NULL WHERE conversation_id = %s AND closed_at IS NULL", (conversation_id,)
    )


def close(conn: Connection, conversation_id: UUID, now: datetime) -> None:
    conn.execute(
        "UPDATE handoff SET closed_at = %s WHERE conversation_id = %s AND closed_at IS NULL",
        (now, conversation_id),
    )
