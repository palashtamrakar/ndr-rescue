"""What people at the desk do for each other: notes, passing a case on, opening one again, and the full phone number."""

import time
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg import Connection

from console import queries
from console.auth import Session
from console.takeover import REASON_MIN, locked_chat, must_run
from core import calls, conversations, events, handoffs, private
from core.context import Context
from core.types import CourierDown, NotFound

NOTE_MAX = 1000


def note(ctx: Context, session: Session, conversation_id: UUID, text: str) -> dict:
    """A note for colleagues. The customer never sees it, and nobody can change it later."""
    text = text.strip()
    if not text:
        raise HTTPException(422, "Write the note first.")
    if len(text) > NOTE_MAX:
        raise HTTPException(422, f"Keep it under {NOTE_MAX} characters.")
    with ctx.db.tx() as conn:
        locked_chat(conn, conversation_id)
        _write(ctx, conn, session, conversation_id, text)
    return {"ok": True}


def _write(ctx: Context, conn: Connection, session: Session, conversation_id: UUID, text: str) -> None:
    now = ctx.clock.now()
    conn.execute(
        "INSERT INTO desk_note (id, conversation_id, author, body, created_at) VALUES (%s, %s, %s, %s, %s)",
        (uuid4(), conversation_id, session.actor, private.hide(text), now),
    )
    events.record(conn, "note_added", now, conversation_id, actor=session.actor)


def pass_on(
    ctx: Context, session: Session, conversation_id: UUID, epoch: int, to: str | None, text: str = ""
) -> dict:
    """Gives my case to a colleague, or with no name to whoever takes it first."""
    now = ctx.clock.now()
    if len(text) > NOTE_MAX:
        raise HTTPException(422, f"Keep the note under {NOTE_MAX} characters.")
    with ctx.db.tx() as conn:
        conv = locked_chat(conn, conversation_id)
        must_run(conv, session, epoch)
        if conversations.overridden_by(conn, conversation_id):
            raise HTTPException(409, "After a STOP override only you may write here, so this case cannot be passed on.")
        call = calls.current(conn, conversation_id)
        if call and call["state"] == "live":
            raise HTTPException(409, "End the call first.")
        if to is not None and to not in queries.colleagues(ctx, conn, session):
            raise HTTPException(422, "Pick a colleague from the list.")
        if text.strip():
            _write(ctx, conn, session, conversation_id, text.strip())
        events.record(conn, "passed_on", now, conversation_id, actor=session.actor, to=to or "anybody")
        if to is None:
            conversations.free(conn, conversation_id, now, session.actor, by=session.actor)
        else:
            if not handoffs.reasons(conn, conversation_id):  # so that it is in their list as a case
                handoffs.open(conn, conversation_id, "asked_human", now)
            conversations.change_owner(conn, conversation_id, f"human:{to}", epoch, now)
    return {"ok": True}


def reopen(ctx: Context, session: Session, conversation_id: UUID, epoch: int, reason: str) -> dict:
    """Opens a closed case again and gives it to this person. Never for somebody who said STOP, in this chat or in
    another one: only a manager can take a STOP back."""
    reason = " ".join(reason.split())
    if len(reason) < REASON_MIN:
        raise HTTPException(422, "Write down why the case is open again.")
    if len(reason) > NOTE_MAX:
        raise HTTPException(422, f"Keep it under {NOTE_MAX} characters.")
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        conv = locked_chat(conn, conversation_id)
        _no_stop(conn, conv)
        if not queries.was_closed(conn, conv):
            raise HTTPException(409, "This is not a closed case.")
        if not conversations.change_owner(conn, conversation_id, session.actor, epoch, now):
            raise HTTPException(409, "This chat changed while you were looking. Check it and try again.")
        handoffs.open(conn, conversation_id, "reopened", now)
        handoffs.take(conn, conversation_id, session.actor, now)
        events.record(conn, "reopened", now, conversation_id, actor=session.actor)
        _write(ctx, conn, session, conversation_id, f"Opened again: {reason}")
    return {"ok": True}


def _no_stop(conn: Connection, conv: dict) -> None:
    if conv["suppressed"] or conversations.said_stop(conn, conv):
        raise HTTPException(409, "This customer said STOP. Nobody may contact them.")
    if not conversations.may_talk(conn, conv):
        raise HTTPException(409, "A STOP stands in the way. Nobody may contact this customer now.")


def phone(ctx: Context, session: Session, conversation_id: UUID) -> dict:
    """The full number, for whoever has the case. It is asked from the courier each time and never saved, and every
    look is written down before the number is shown."""

    def allowed(conn: Connection) -> dict:
        conv = locked_chat(conn, conversation_id)
        _no_stop(conn, conv)
        if conv["owner"] != session.actor:
            raise HTTPException(409, "Take the chat over first. Then you can see the number.")
        return conv

    with ctx.db.tx() as conn:
        conv = allowed(conn)
    try:  # no database transaction is open during a courier call
        ndr = ctx.courier.get_ndr(conv["tenant_ref"], conv["awb"], time.monotonic() + 8)
    except CourierDown, NotFound:
        raise HTTPException(503, "The courier system did not answer. Try again in a minute.") from None
    if ndr is None or not ndr.phone:
        raise HTTPException(404, "The courier system has no number for this parcel.")
    with ctx.db.tx() as conn:
        allowed(conn)  # a STOP may have come meanwhile
        events.record(conn, "phone_seen", ctx.clock.now(), conversation_id, actor=session.actor)
    return {"phone": ndr.phone}
