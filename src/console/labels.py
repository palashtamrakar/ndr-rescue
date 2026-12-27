"""The label screen: a person checks what the reader understood.

The chat part saves with every message how likely it is to be picked (`sample` in chat/readings.py, explained in
docs/reader.md). Here everything with a chance of 1 is shown, such as every possible STOP, and a fair draw from the
rest. Anything marked "the bot got this wrong" comes first.
"""

from uuid import UUID

from fastapi import HTTPException
from psycopg import Connection

from console import words
from console.auth import Session
from core import events
from core.context import Context
from core.types import ACTS, SLOTS

SHOW = 20
DAYS = ("TODAY", "TOMORROW", "DAY_AFTER", "PLUS_3", "MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN",
        "PAST", "UNCLEAR", "LATER_THAN_WINDOW")  # fmt: skip

# The desk marked this message, or the bot's answer to it
FLAGGED = """EXISTS (SELECT 1 FROM event e WHERE e.conversation_id = r.conversation_id AND e.kind = 'flagged'
  AND NOT e.detail ? 'undone' AND (e.detail->>'seq' IS NULL OR m.seq = (SELECT max(x.seq) FROM message x WHERE x.conversation_id = m.conversation_id
         AND x.sender = 'customer' AND x.seq <= (e.detail->>'seq')::int)))"""
ROWS = f"""SELECT r.*, m.body, m.seq, c.awb, coalesce(r.sample_prob, 1) >= 1 AS must,
  {FLAGGED} AS flagged
  FROM message_reading r JOIN message m ON m.id = r.message_id JOIN conversation c ON c.id = r.conversation_id"""


# A draw from the message id, so the list does not change on reload.
PICKED = """('x' || left(encode(sha256(message_id::text::bytea), 'hex'), 8))::bit(32)::bigint
            < sample_prob * 4294967296"""


def _questions(conn: Connection, asked: list[tuple[UUID, int]]) -> dict:
    """Our message before each of these, with its choices. A bare "1" means nothing without it."""
    if not asked:
        return {}
    rows = conn.execute(
        """SELECT a.id, a.seq, q.body, q.options, m.body AS said FROM unnest(%s::uuid[], %s::int[]) AS a(id, seq)
           JOIN message m ON m.conversation_id = a.id AND m.seq = a.seq
           JOIN LATERAL (SELECT body, options FROM message WHERE conversation_id = a.id AND seq < a.seq
                         AND sender <> 'customer' ORDER BY seq DESC LIMIT 1) q ON true""",
        ([a[0] for a in asked], [a[1] for a in asked]),
    )
    found = {}
    for r in rows:
        options = [{"label": o["label"].split(" / ")[0], "picked": o["send"] == r["said"].strip()} for o in r["options"] or []]
        found[r["id"], r["seq"]] = {"text": words.hide_phones(r["body"]), "options": options}
    return found


def queue(conn: Connection) -> dict:
    """The next messages to check: flagged ones first, then all that must be checked, then the draw. The database
    looks at every unchecked message, so newer ones never push a STOP off the list. What the reader made of it is not
    in here: who sees an answer first tends to agree with it."""
    due = conn.execute(
        f"""SELECT *, count(*) OVER () AS waiting FROM ({ROWS} WHERE r.label_at IS NULL AND c.mode = 'live') x
            WHERE flagged OR must OR {PICKED}
            ORDER BY flagged DESC, must DESC, created_at DESC, message_id LIMIT {SHOW}"""
    ).fetchall()
    questions = _questions(conn, [(r["conversation_id"], r["seq"]) for r in due])
    return {
        "waiting": due[0]["waiting"] if due else 0,
        "acts": [*ACTS, "unsure"],
        "days": DAYS,
        "slots": SLOTS,
        "readings": [
            {
                "message_id": str(r["message_id"]),
                "conversation_id": str(r["conversation_id"]),
                "awb": r["awb"],
                "text": words.hide_phones(r["body"]),
                "language": words.LANGUAGE.get(r["language"], r["language"]),
                "flagged": r["flagged"],
                "question": questions.get((r["conversation_id"], r["seq"])),
            }
            for r in due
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
                 label_at = %s, label_blind = 1, reader_right = %s, sample_prob = coalesce(sample_prob, 1)
               WHERE message_id = %s""",
            (act, day, slot, session.actor, ctx.clock.now(), int(right), message_id),
        )  # fmt: skip
        events.record(
            conn, "labelled", ctx.clock.now(), row["conversation_id"], actor=session.actor,
            seq=row["seq"], right=right,
        )  # fmt: skip
    asked = row["status"] == "ok" and "request_slot" in (row["acts"] or [])
    read_as = {
        "act": _read_as(row),
        "day": row["day"] if asked else None,
        "slot": row["slot"] if asked else None,
    }
    return {"ok": True, "right": right, "read_as": read_as}
