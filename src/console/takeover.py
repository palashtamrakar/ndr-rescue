"""Taking a chat over, handing it back, closing it, opting out, and answering a STOP pop-up.

Ownership only changes through `conversations.change_owner`, and STOP only through the chat part.
"""

import logging
from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from psycopg import Connection

from console import queries, words
from console.auth import Session
from core import conversations, events, handoffs, jobs, proposals
from core.context import Context
from core.types import OPEN_WRITES

log = logging.getLogger("console")


def locked_chat(conn: Connection, conversation_id: UUID) -> dict:
    conv = conversations.lock(conn, conversation_id)
    if conv is None:
        raise HTTPException(404, "No such chat.")
    return conv


def must_run(conv: dict, session: Session, epoch: int) -> None:
    """Only the person who runs the chat, looking at its current state."""
    if conv["suppressed"]:
        raise HTTPException(409, "This customer opted out.")
    if conv["stop_requested_at"]:
        raise HTTPException(409, "A STOP is waiting for an answer in this chat.")
    if conv["owner"] == "bot":
        raise HTTPException(409, "The bot has this chat. Take it over first.")
    if conv["owner"] != session.actor:
        raise HTTPException(409, f"{words.person(conv['owner'])} has this chat.")
    if conv["owner_epoch"] != epoch:
        raise HTTPException(409, "This chat changed while you were looking. Check it and try again.")


def take_over(ctx: Context, session: Session, conversation_id: UUID, epoch: int) -> dict:
    with ctx.db.tx() as conn:
        if conversations.change_owner(conn, conversation_id, session.actor, epoch, ctx.clock.now()):
            return {"ok": True}
        conv = conversations.get(conn, conversation_id)
    if conv is None:
        raise HTTPException(404, "No such chat.")
    if conv["suppressed"]:
        raise HTTPException(409, "This customer opted out, so there is nothing to take over.")
    if conv["stop_requested_at"]:
        raise HTTPException(409, "A STOP is waiting for an answer in this chat.")
    if conv["owner"] == session.actor:
        return {"ok": True}  # a double click
    if conv["owner"] != "bot":
        raise HTTPException(409, f"{words.person(conv['owner'])} has this chat.")
    raise HTTPException(409, "This chat changed while you were looking. Check it and try again.")


def _nothing_open(conn: Connection, conv: dict, closing: bool) -> None:
    """A change that nobody confirmed must not leave the desk with the chat."""
    writes = queries.shipment_writes(conn, conv["tenant_ref"], conv["awb"])
    if queries.stuck_write(writes):
        raise HTTPException(409, "A change was never confirmed. Check it with the courier first.")
    if closing and any(w["op"] != "opt_out" and w["state"] in OPEN_WRITES for w in writes):
        raise HTTPException(409, "A write is still being confirmed. Close after its result is known.")


def _nothing_new(conn: Connection, conversation_id: UUID, seen: int | None) -> None:
    """A customer who wrote in the last second must not be closed on, or handed over without a word."""
    if conversations.wrote_after(conn, conversation_id, seen):
        raise HTTPException(409, "The customer has just written. Read it first, then try again.")


def _said(happened: str | None) -> str:
    if happened not in words.HAPPENED:
        raise HTTPException(422, "Say what happened.")
    return happened


def _opt_out(ctx: Context, session: Session, conversation_id: UUID, action: str) -> dict:
    ctx.chat.opt_out(conversation_id, session.actor)
    with ctx.db.tx() as conn:
        events.record(
            conn, "operator_action", ctx.clock.now(), conversation_id, actor=session.actor, action=action
        )
    return {"ok": True, "opted_out": True}


def hand_back(
    ctx: Context,
    session: Session,
    conversation_id: UUID,
    epoch: int,
    happened: str | None = None,
    seen: int | None = None,
) -> dict:
    """Voids the open read-back and lets the bot carry on. If the bot cannot, the chat stays with the desk. After a STOP override the bot may never message
    this customer again, so handing back opts them out instead."""
    with ctx.db.tx() as conn:
        conv = locked_chat(conn, conversation_id)
        must_run(conv, session, epoch)
        overridden = conversations.overridden_by(conn, conversation_id) is not None
        if not overridden:
            _nothing_open(conn, conv, closing=False)
            _said(happened)
            _nothing_new(conn, conversation_id, seen)
            proposals.void_current(conn, conversation_id)
            conversations.update(conn, conversation_id, stop_check=False)  # a person has looked
            conversations.change_owner(
                conn, conversation_id, "bot", epoch, ctx.clock.now(), happened=happened, by=session.actor
            )
    if overridden:
        return _opt_out(ctx, session, conversation_id, "handback_opt_out")
    try:
        ctx.chat.resume(conversation_id)
    except Exception:
        log.exception("resume failed after a hand-back")
        with ctx.db.tx() as conn:
            handoffs.open(conn, conversation_id, "bot_failed", ctx.clock.now())
        return {"ok": True, "warning": "Handed back, but the bot could not restart. Check this chat."}
    return {"ok": True}


def close(
    ctx: Context,
    session: Session,
    conversation_id: UUID,
    epoch: int,
    happened: str | None = None,
    seen: int | None = None,
) -> dict:
    """The desk is done. The case leaves the queue and the bot answers if the customer writes again. After a
    STOP override the bot may not, so closing opts the customer out."""
    with ctx.db.tx() as conn:
        conv = locked_chat(conn, conversation_id)
        must_run(conv, session, epoch)
        overridden = conversations.overridden_by(conn, conversation_id) is not None
        if not overridden:
            _nothing_open(conn, conv, closing=True)
            _said(happened)
            _nothing_new(conn, conversation_id, seen)
            now = ctx.clock.now()
            proposals.void_current(conn, conversation_id)
            jobs.cancel(conn, conversation_id, ("reminder", "silent_handoff"))
            handoffs.close(conn, conversation_id, now)
            phase = {"booked": "BOOKED", "returned": "RETURNING"}.get(conv["outcome"], "CLOSED_POLITELY")
            conversations.update(
                conn, conversation_id, phase=phase, desk_reason=None, stop_check=False, open_question=None
            )
            conversations.change_owner(
                conn, conversation_id, "bot", epoch, now, closed=True, happened=happened, by=session.actor
            )
            events.record(conn, "operator_action", now, conversation_id, actor=session.actor, action="close")
    if overridden:
        return _opt_out(ctx, session, conversation_id, "close_opt_out")
    return {"ok": True}


def opt_out(ctx: Context, session: Session, conversation_id: UUID) -> dict:
    """Any operator may do this, whoever runs the chat: it only ever stops messages."""
    with ctx.db.tx() as conn:
        conv = conversations.get(conn, conversation_id)
    if conv is None:
        raise HTTPException(404, "No such chat.")
    if conv["suppressed"]:
        return {"ok": True, "opted_out": True}
    return _opt_out(ctx, session, conversation_id, "opt_out")


def override_stop(ctx: Context, session: Session, conversation_id: UUID, seen: int | None = None) -> dict:
    with ctx.db.tx() as conn:
        conv = locked_chat(conn, conversation_id)
        if conv["suppressed"]:
            raise HTTPException(409, "Too late: this customer is already opted out.")
        if not conv["stop_requested_at"]:
            raise HTTPException(409, "No STOP is waiting in this chat.")
        if conv["owner"] != session.actor:
            raise HTTPException(409, f"Only {words.person(conv['owner'])} can override: it is their chat.")
        if not conversations.override_allowed(conn):
            raise HTTPException(409, "Overriding a STOP is switched off. This customer will be opted out.")
        late = ctx.clock.now() - conv["stop_requested_at"] >= timedelta(seconds=ctx.settings.stop_popup_s)
    if late:  # the timer job may be a moment behind: the rule holds all the same
        ctx.chat.opt_out(conversation_id, "timer")
        raise HTTPException(409, "The time was up, so the customer has been opted out.")
    if not ctx.chat.override_stop(conversation_id, session.actor, seen):
        with ctx.db.tx() as conn:
            _nothing_new(conn, conversation_id, seen)
        raise HTTPException(409, "The pop-up was already answered.")
    return {"ok": True}
