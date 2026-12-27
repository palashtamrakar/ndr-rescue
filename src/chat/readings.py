"""One `message_reading` row per customer message, with no text: docs/reader.md."""

import re
from datetime import datetime
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from core import jobs
from core.types import Asked, Reading

CHECK_ALL_BOOKINGS_UNTIL = 234
CHECK_ALL_YES_UNTIL = 100  # for each of: a yes to a return, to an address, to a payment
# Broad on purpose: it only decides which messages a person looks at, never what the bot does.
STOP_LIKE = re.compile(
    r"\b(?:stop|unsubscribe|block|spam|remove|enough|band|bandh|bund|mat|niruthu\w*|nirutthu\w*|nippatt\w*|venam|"
    r"vendam|vendaam|podhum|bas)\b|(?:do ?n[o'’]?t|never|no more) (?:message|msg|text|call|contact|disturb)"
    r"|बंद|बन्द|रोक|मत |बस |நிறுத்த|வேண்டாம்|வேணாம்|போதும்|அனுப்பாதீ|அனுப்பாதே",
    re.I,
)


def save(
    conn: Connection,
    message_id: UUID,
    conversation_id: UUID,
    text: str,
    asked: Asked | None,
    r: Reading,
    now: datetime,
) -> None:
    """A message that was read twice, because the question changed meanwhile, keeps the second reading."""
    stratum, chance = sample(conn, text, asked, r)
    signals = r["signals"] or {}
    if r["maybe"] or r["stop_hint"]:  # for the desk's card
        signals = signals | {"maybe": r["maybe"], "stop_hint": r["stop_hint"]}
    pending = (asked or {}).get("pending") or {}
    row = {
        "message_id": message_id, "conversation_id": conversation_id, "created_at": now,
        "model_version": r["model_version"], "rules_version": signals.get("rules_version"),
        "asked_kind": (asked or {}).get("kind"), "asked_act": pending.get("act"), "language": r["language"],
        "text_length": len(text), "signals": Jsonb(signals), "rules_act": signals.get("rules_act"),
        "clf_act": signals.get("clf_act"), "status": r["status"], "acts": r["acts"], "day": r["day"],
        "slot": r["slot"], "why": r["why"], "stratum": stratum, "sample_prob": chance,
    }  # fmt: skip
    names = list(row)
    conn.execute(
        f"""INSERT INTO message_reading ({", ".join(names)}) VALUES ({", ".join(f"%({n})s" for n in names)})
            ON CONFLICT (message_id) DO UPDATE SET {", ".join(f"{n} = excluded.{n}" for n in names[2:])}""",
        row,
    )


# ---- Every message gets its answer once, also if the app stops half way
def expect(conn: Connection, conversation_id: UUID, by: datetime) -> None:
    """Saved together with a message: if it has no answer `by` then, the job `finish_message` gives it one. A job
    that is waiting already stays as it is, or a busy chat would put an older message off for ever."""
    if not conn.execute(
        "SELECT 1 FROM job WHERE conversation_id = %s AND kind = 'finish_message' AND state = 'waiting'",
        (conversation_id,),
    ).fetchone():
        jobs.schedule(conn, "finish_message", by, conversation_id, priority=1)


def finish(conn: Connection, message_id: UUID, action_taken: str) -> None:
    """The message has its answer. Saved in the same transaction as that answer. Only the first call counts."""
    row = conn.execute(
        """UPDATE message_reading SET action_taken = %s WHERE message_id = %s AND action_taken IS NULL
           RETURNING conversation_id""",
        (action_taken, message_id),
    ).fetchone()
    if row and not unfinished(conn, row["conversation_id"]):
        jobs.cancel(conn, row["conversation_id"], ("finish_message",))


def finished(conn: Connection, message_id: UUID) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM message_reading WHERE message_id = %s AND action_taken IS NOT NULL", (message_id,)
        ).fetchone()
        is not None
    )


def unfinished(conn: Connection, conversation_id: UUID) -> list[dict]:
    """The customer's messages that have no answer yet, oldest first. `passed`: a later one has."""
    return conn.execute(
        """SELECT m.*, EXISTS (SELECT 1 FROM message n JOIN message_reading d ON d.message_id = n.id
             WHERE n.conversation_id = m.conversation_id AND n.seq > m.seq AND d.action_taken IS NOT NULL) AS passed
           FROM message m LEFT JOIN message_reading r ON r.message_id = m.id
           WHERE m.conversation_id = %s AND m.sender = 'customer' AND r.action_taken IS NULL ORDER BY m.seq""",
        (conversation_id,),
    ).fetchall()


def _checked(conn: Connection, stratum: str) -> int:
    return conn.execute(
        "SELECT count(*) AS n FROM message_reading WHERE stratum = %s AND label_act IS NOT NULL", (stratum,)
    ).fetchone()["n"]


def sample(conn: Connection, text: str, asked: Asked | None, r: Reading) -> tuple[str, float]:
    """Which group this message is in, and the chance that a person should check it."""
    if r["status"] in ("stop", "pause"):
        return r["status"], 1.0
    if not r["stop_hint"] and STOP_LIKE.search(text):
        return "stop_word", 1.0
    if "request_slot" in r["acts"]:
        return "booking", 1.0 if _checked(conn, "booking") < CHECK_ALL_BOOKINGS_UNTIL else 0.2
    pending = ((asked or {}).get("pending") or {}).get("act")
    if r["acts"] == ["confirm"] and pending in ("refuse_delivery", "fix_address", "pay_online"):
        group = f"yes_{pending}"  # this yes changes something, like a booking
        return group, 1.0 if _checked(conn, group) < CHECK_ALL_YES_UNTIL else 0.2
    if r["status"] == "unsure":
        return "unsure", 0.25
    s = r["signals"] or {}
    if s.get("clf_act") != s.get("rules_act") and r["acts"] == [s.get("clf_act")]:
        return "classifier_alone", 0.25
    return "rest", 0.1
