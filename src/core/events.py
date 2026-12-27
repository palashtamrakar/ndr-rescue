"""The timeline. Holds IDs, codes, dates and counts only: never message text, a phone or an address."""

import logging
from datetime import datetime
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from core.types import EVENT_KINDS

log = logging.getLogger("chat")
# Looks alone say nothing about what happened to the customer
QUIET = {"chat_opened", "labelled", "flagged"}


def record(
    conn: Connection,
    kind: str,
    now: datetime,
    conversation_id: UUID | None = None,
    awb: str | None = None,
    actor: str = "bot",
    **detail: str | int | float | bool | None,
) -> None:
    if kind not in EVENT_KINDS:
        raise ValueError(f"unknown event kind {kind}")
    for key, value in detail.items():
        if (
            not isinstance(value, str | int | float | bool | None)
            or isinstance(value, str)
            and len(value) > 80
        ):
            raise ValueError(f"event detail {key} must be a short code or a number")
    if awb is None and conversation_id is not None:
        awb = conn.execute("SELECT awb FROM conversation WHERE id = %s", (conversation_id,)).fetchone()["awb"]
    conn.execute(
        "INSERT INTO event (conversation_id, awb, kind, actor, detail, at) VALUES (%s, %s, %s, %s, %s, %s)",
        (conversation_id, awb, kind, actor, Jsonb(detail), now),
    )
    if kind not in QUIET:  # the start of the chat's own number: enough to follow one chat, and private to nobody
        codes = " ".join(f"{k}={detail[k]}" for k in ("op", "state", "code") if detail.get(k))
        log.info("chat=%s %s %s", str(conversation_id)[:8], kind, codes)
