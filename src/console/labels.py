"""The label screen: a person checks what the reader understood.

What gets checked (the approach, section 11): every stop, every pause, every message with a stop-like word,
every booking until 234 are done and then 20%, a quarter of unsure messages and of those the classifier settled
alone, and 10% of the rest. Anything marked "the bot got this wrong" comes first.
"""

import hashlib
import re
from uuid import UUID

from fastapi import HTTPException
from psycopg import Connection

from console import words
from console.auth import Session
from core import events
from core.context import Context
from core.types import ACTS, SLOTS

BOOKINGS_ALL = 234
SHOW = 20
DAYS = ("TODAY", "TOMORROW", "DAY_AFTER", "PLUS_3", "MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN",
        "PAST", "UNCLEAR", "LATER_THAN_WINDOW")  # fmt: skip
STOP_LIKE = re.compile(r"(?i)\b(stop|unsubscribe|band karo|mat bhej\w*|niruthu\w*)\b|बंद|மெசேஜ் வேண்டாம்")


def chance(row: dict, bookings_checked: int) -> float:
    """How likely this message is to be picked. The chat part's own figure wins if it saved one."""
    if row["sample_prob"]:
        return row["sample_prob"]
    if row["status"] in ("stop", "pause") or STOP_LIKE.search(row["body"]):
        return 1.0
    if row["booking"]:
        return 1.0 if bookings_checked < BOOKINGS_ALL else 0.2
    if row["status"] == "unsure" or (row["clf_act"] and not row["rules_act"]):
        return 0.25
    return 0.1


def _picked(message_id: UUID, p: float) -> bool:
    """A fixed draw from the message id, so the list does not change on reload."""
    return int(hashlib.sha256(str(message_id).encode()).hexdigest()[:8], 16) < p * 0x100000000


ROWS = """SELECT r.*, m.body, m.seq, c.awb,
  EXISTS (SELECT 1 FROM proposal p WHERE p.conversation_id = r.conversation_id
          AND p.confirmed_by = 'message:' || m.seq) AS booking,
  EXISTS (SELECT 1 FROM event e WHERE e.conversation_id = r.conversation_id AND e.kind = 'flagged'
          AND (e.detail->>'seq' IS NULL OR (e.detail->>'seq')::int IN (m.seq, m.seq + 1))) AS flagged
  FROM message_reading r JOIN message m ON m.id = r.message_id JOIN conversation c ON c.id = r.conversation_id"""


def _bookings_checked(conn: Connection) -> int:
    return conn.execute(
        """SELECT count(*) AS n FROM message_reading r JOIN message m ON m.id = r.message_id
           WHERE r.label_at IS NOT NULL AND EXISTS (SELECT 1 FROM proposal p
             WHERE p.conversation_id = r.conversation_id AND p.confirmed_by = 'message:' || m.seq)"""
    ).fetchone()["n"]


def queue(conn: Connection) -> dict:
    """The next messages to check, flagged ones first, then newest."""
    rows = conn.execute(
        f"""SELECT * FROM ({ROWS} WHERE r.label_at IS NULL AND c.mode = 'live') x
            ORDER BY flagged DESC, created_at DESC LIMIT 500"""
    ).fetchall()
    done = _bookings_checked(conn)
    due = [r for r in rows if r["flagged"] or _picked(r["message_id"], chance(r, done))]
    return {
        "waiting": len(due),
        "acts": [*ACTS, "unsure"],
        "days": DAYS,
        "slots": SLOTS,
        "readings": [
            {
                "message_id": str(r["message_id"]),
                "conversation_id": str(r["conversation_id"]),
                "awb": r["awb"],
                "text": words.hide_phones(r["body"]),
                "status": r["status"],
                "acts": r["acts"] or [],
                "day": r["day"],
                "slot": r["slot"],
                "language": r["language"],
                "flagged": r["flagged"],
            }
            for r in due[:SHOW]
        ],
    }


def _read_as(row: dict) -> str:
    """The one request the reader named, in the label's words."""
    if row["status"] in ("stop", "pause"):
        return "opt_out"
    if row["status"] == "unsure" or not row["acts"]:
        return "unsure"
    return row["acts"][0]


def label(
    ctx: Context, session: Session, message_id: UUID, act: str, day: str | None, slot: str | None
) -> dict:
    if act not in (*ACTS, "unsure") or day not in (None, *DAYS) or slot not in (None, *SLOTS):
        raise HTTPException(422, "Pick a request, and a day and slot from the lists.")
    with ctx.db.tx() as conn:
        row = conn.execute(f"{ROWS} WHERE r.message_id = %s", (message_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "No reading for that message.")
        right = act == _read_as(row) and (act != "request_slot" or (day, slot) == (row["day"], row["slot"]))
        conn.execute(
            """UPDATE message_reading SET label_act = %s, label_day = %s, label_slot = %s, label_by = %s,
                 label_at = %s, label_blind = 0, reader_right = %s, sample_prob = %s WHERE message_id = %s""",
            (act, day, slot, session.actor, ctx.clock.now(), int(right),
             chance(row, _bookings_checked(conn)), message_id),
        )  # fmt: skip
        events.record(
            conn, "labelled", ctx.clock.now(), row["conversation_id"], actor=session.actor,
            seq=row["seq"], right=right,
        )  # fmt: skip
    return {"ok": True, "right": right}
