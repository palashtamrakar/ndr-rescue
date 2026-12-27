"""The only way a message is saved. Every outgoing message goes through `send`, which can refuse."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from core import conversations, events, private
from core.types import BotMessage

STOP_REPLY = "opt_out_done"  # the one message allowed after STOP
HOLDING = "holding"  # the one line a test hook may get while a person runs the chat


class TooMany(Exception):
    """One chat sent more messages in a minute than the caller allows. Nothing was saved."""


def _next_seq(conn: Connection, conversation_id: UUID) -> int:
    row = conn.execute(
        "SELECT coalesce(max(seq), 0) + 1 AS n FROM message WHERE conversation_id = %s", (conversation_id,)
    )
    return row.fetchone()["n"]


def save_customer(
    conn: Connection,
    conversation_id: UUID,
    text: str,
    now: datetime,
    client_id: str | None = None,
    per_minute: int | None = None,
    seen: int | None = None,
) -> tuple[dict, bool]:
    """Returns (message row, True if new). The same client_id twice gives the first row back, whatever the limit.
    Raises TooMany if there are already `per_minute` messages from the last minute."""
    conversations.lock(conn, conversation_id)
    if client_id:
        old = conn.execute(
            "SELECT * FROM message WHERE conversation_id = %s AND client_id = %s",
            (conversation_id, client_id),
        ).fetchone()
        if old:
            return old, False
    if per_minute is not None:
        lately = conn.execute(
            """SELECT count(*) AS n FROM message WHERE conversation_id = %s AND sender = 'customer'
               AND created_at > %s""",
            (conversation_id, now - timedelta(minutes=1)),
        ).fetchone()["n"]
        if lately >= per_minute:
            raise TooMany
    row = conn.execute(
        """INSERT INTO message (id, conversation_id, seq, sender, body, client_id, seen_seq, created_at)
           VALUES (%s, %s, %s, 'customer', %s, %s, %s, %s) RETURNING *""",
        (uuid4(), conversation_id, _next_seq(conn, conversation_id), private.hide(text), client_id, seen, now),
    ).fetchone()
    conn.execute(
        "UPDATE conversation SET last_customer_message_at = %s WHERE id = %s", (now, conversation_id)
    )
    events.record(conn, "customer_message", now, conversation_id, actor="customer", seq=row["seq"])
    return row, True


def send(
    conn: Connection,
    conversation_id: UUID,
    text: str,
    now: datetime,
    sender: str = "bot",
    expected_epoch: int | None = None,
    template_id: str | None = None,
    language: str | None = None,
    options: list[dict] | None = None,
) -> BotMessage | None:
    """Saves an outgoing message, or returns None if it may not be sent:

    - the customer opted out (except the one STOP reply)
    - a STOP pop-up is waiting for the operator
    - the chat changed hands since `expected_epoch` was read
    - the sender does not run this chat, or the operator overrode a STOP and this is someone else
    - the same person said STOP in another live chat: nobody writes while its pop-up waits, and after an
      override the bot never does
    - an operator overrode a STOP, but a manager has switched overriding off since
    """
    conv = conversations.lock(conn, conversation_id)
    if template_id == STOP_REPLY:
        done = conn.execute(
            "SELECT 1 FROM message WHERE conversation_id = %s AND template_id = %s",
            (conversation_id, STOP_REPLY),
        ).fetchone()
        if done or not conv["suppressed"]:
            return None
    else:
        if conv["suppressed"] or conv["stop_requested_at"] or conversations.said_stop(conn, conv):
            return None
        if expected_epoch is not None and conv["owner_epoch"] != expected_epoch:
            return None
        if conv["owner"] != sender and template_id != HOLDING:
            return None
        if conv["stop_override_by"] and conv["stop_override_by"] != sender:
            return None
        if conversations.stop_waits_elsewhere(conn, conversation_id):
            return None
        people_may = sender != "bot" and conversations.override_allowed(conn)
        if not people_may and conversations.overridden_by(conn, conversation_id):
            return None
    seq = _next_seq(conn, conversation_id)
    conn.execute(
        """INSERT INTO message (id, conversation_id, seq, sender, body, template_id, language, options, created_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            uuid4(),
            conversation_id,
            seq,
            sender,
            text,
            template_id,
            language,
            Jsonb(options) if options else None,
            now,
        ),
    )
    kind = "bot_message" if sender == "bot" else "operator_message"
    events.record(conn, kind, now, conversation_id, actor=sender, seq=seq, template=template_id)
    return BotMessage(seq=seq, text=text, options=options)
