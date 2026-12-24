"""One `message_reading` row per customer message, with no text: final approach.md, section 11."""

import re
from datetime import datetime
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from core.types import Asked, Reading

CHECK_ALL_BOOKINGS_UNTIL = 234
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


def finish(conn: Connection, message_id: UUID, action_taken: str) -> None:
    conn.execute(
        "UPDATE message_reading SET action_taken = %s WHERE message_id = %s", (action_taken, message_id)
    )


def sample(conn: Connection, text: str, asked: Asked | None, r: Reading) -> tuple[str, float]:
    """Which group this message is in, and the chance that a person should check it."""
    if r["status"] in ("stop", "pause"):
        return r["status"], 1.0
    if not r["stop_hint"] and STOP_LIKE.search(text):
        return "stop_word", 1.0
    if "request_slot" in r["acts"]:
        done = conn.execute(
            "SELECT count(*) AS n FROM message_reading WHERE stratum = 'booking' AND label_act IS NOT NULL"
        ).fetchone()["n"]
        return "booking", 1.0 if done < CHECK_ALL_BOOKINGS_UNTIL else 0.2
    if r["status"] == "unsure":
        return "unsure", 0.25
    s = r["signals"] or {}
    if s.get("clf_act") != s.get("rules_act") and r["acts"] == [s.get("clf_act")]:
        return "classifier_alone", 0.25
    return "rest", 0.1
