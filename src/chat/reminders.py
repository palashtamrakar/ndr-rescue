"""Timed work: the first message, the one reminder, handing silent chats to the desk, and hand-back."""

import logging
import time
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from chat import engine, stop
from core import conversations, handoffs, jobs, proposals
from core.types import CourierDown, NotFound, Shipment

log = logging.getLogger("chat")
TIMERS = ("reminder", "silent_handoff")
READ_S = 5  # for one shipment read inside a job, so the job threads stay free
FRESH = timedelta(hours=24)


def handlers(chat) -> dict:
    return {
        "first_contact": lambda job: first_contact(chat, job["conversation_id"]),
        "reminder": lambda job: remind(chat, job["conversation_id"]),
        "silent_handoff": lambda job: hand_over_silent(chat, job["conversation_id"]),
    }


# ---- First contact
def first_contact(chat, cid: UUID) -> datetime | None:
    """A first attempt from the last 24 hours is messaged at once. For anything else, read the shipment first:
    it may be booked, returned or opted out by now."""
    ctx, now = chat.ctx, chat.ctx.clock.now()
    with ctx.db.tx() as conn:
        conv, ndr = conversations.get(conn, cid), conversations.ndr_of(conn, cid)
    if conv["phase"] != "NEW" or conv["suppressed"] or conv["owner"] != "bot":
        return None
    fresh = now - ndr["attempted_at"] < FRESH
    if not (ndr["attempt_no"] == 1 and fresh):
        try:
            ship = ctx.courier.get_shipment(
                conv["tenant_ref"], conv["awb"], time.monotonic() + READ_S, priority=2 if fresh else 3
            )
        except CourierDown:
            return now + timedelta(minutes=1)
        except NotFound as e:
            log.warning("no first contact: the courier system does not know this %s", *e.args[:1])
            if e.args[:1] == ("key",):
                return now + timedelta(minutes=30)
            with ctx.db.tx() as conn:
                conv = conversations.lock(conn, cid)
                if conv["phase"] == "NEW" and conv["owner"] == "bot":
                    handoffs.open(conn, cid, "not_found", now)
            return None
        with ctx.db.tx() as conn:
            save_shipment(conn, cid, ship, now)
    chat.start(cid)
    return None


def save_shipment(conn: Connection, cid: UUID, ship: Shipment, now: datetime) -> None:
    conversations.update(conn, cid, shipment=ship.to_json(), shipment_at=now)


def settled_phase(shipment: dict | None) -> str | None:
    """The state a chat should be in when the TMS already has an outcome."""
    status = (shipment or {}).get("status")
    if status == "REATTEMPT_SCHEDULED" or (shipment or {}).get("next_attempt"):
        return "BOOKED"
    return "RETURNING" if status and status.startswith("RTO") else None


# ---- Silence
def set_timer(ctx, conn: Connection, cid: UUID, sent: bool) -> None:
    """After each bot message the clock starts again: first the reminder, once ever, then the desk."""
    conv, now, s = conversations.get(conn, cid), ctx.clock.now(), ctx.settings
    if not _waiting(conv):
        jobs.cancel(conn, cid, TIMERS)
    elif sent:
        if conv["reminder_sent_at"] is None and jobs.schedule(
            conn, "reminder", now + timedelta(minutes=s.reminder_min), cid
        ):
            jobs.cancel(conn, cid, ("silent_handoff",))
        else:
            jobs.schedule(conn, "silent_handoff", now + timedelta(minutes=s.handoff_min), cid)


def _waiting(conv: dict) -> bool:
    """Still the bot's chat, not opted out, not settled, and a question is open."""
    silent = conv["suppressed"] or conv["stop_check"] or conv["stop_requested_at"]
    return conv["owner"] == "bot" and not silent and conv["phase"] in engine.WAITING


def _last_message(conn: Connection, cid: UUID) -> dict:
    return conn.execute(
        "SELECT sender, created_at FROM message WHERE conversation_id = %s ORDER BY seq DESC LIMIT 1", (cid,)
    ).fetchone()


def remind(chat, cid: UUID) -> datetime | None:
    ctx = chat.ctx
    try:
        with chat.lease(cid, 1):
            with ctx.db.tx() as conn:
                conv = conversations.lock(conn, cid)
                if not _waiting(conv) or conv["reminder_sent_at"]:
                    return None
                last = _last_message(conn, cid)
                due = last["created_at"] + timedelta(minutes=ctx.settings.reminder_min)
                if ctx.clock.now() < due:
                    return due
                if last["sender"] == "customer":  # we owe them an answer, so a reminder would be wrong
                    _to_desk(ctx, conn, conv)
                    return None
                view = chat.view(conn, conv)
            chat.apply(cid, conv["owner_epoch"], engine.remind(view), reminder=True)
    except conversations.Busy:
        return ctx.clock.now() + timedelta(seconds=30)
    return None


def hand_over_silent(chat, cid: UUID) -> datetime | None:
    ctx = chat.ctx
    try:
        with chat.lease(cid, 1), ctx.db.tx() as conn:
            conv = conversations.lock(conn, cid)
            if not _waiting(conv):
                return None
            last = _last_message(conn, cid)
            due = (
                last["created_at"] + timedelta(minutes=ctx.settings.handoff_min) if last else ctx.clock.now()
            )
            if ctx.clock.now() < due:
                return due
            _to_desk(ctx, conn, conv)
    except conversations.Busy:
        return ctx.clock.now() + timedelta(seconds=30)
    return None


def _to_desk(ctx, conn: Connection, conv: dict) -> None:
    """Choices stay open, so a late "1" still works. An unanswered read-back does not."""
    if (conv["open_question"] or {}).get("proposal_id"):
        proposals.void_current(conn, conv["id"])
        conversations.update(conn, conv["id"], open_question=None)
    reason = "fixed_no_slot" if conv["draft"].get("fixed") else "no_reply"
    handoffs.open(conn, conv["id"], reason, ctx.clock.now())


# ---- Hand-back
def resume(chat, cid: UUID) -> None:
    """A person gave the chat back. Reads the shipment again, drops old questions and waits for the customer.
    After a STOP override the bot must never write again, so handing back opts the customer out."""
    ctx = chat.ctx
    with ctx.db.tx() as conn:
        conv, overrode = conversations.get(conn, cid), conversations.overridden_by(conn, cid)
    if conv["suppressed"]:
        return
    if overrode:
        chat.opt_out(cid, overrode)
        return
    try:
        ship = ctx.courier.get_shipment(conv["tenant_ref"], conv["awb"], time.monotonic() + READ_S)
    except CourierDown, NotFound:
        ship = None  # go on with what we knew
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        conv = conversations.lock(conn, cid, person=bool(ship and ship.opted_out))
        if conv["suppressed"]:
            return
        if ship:
            save_shipment(conn, cid, ship, now)
            if ship.opted_out:
                stop.silence(ctx, conn, cid, "tms")
                return
        proposals.void_current(conn, cid)
        writing = conn.execute(
            """SELECT 1 FROM tms_write WHERE conversation_id = %s AND op <> 'opt_out'
               AND state IN ('prepared','sending','unknown') LIMIT 1""",
            (cid,),
        ).fetchone()
        known = settled_phase(ship.to_json() if ship else conv["shipment"])
        settled = known or {"booked": "BOOKED", "returned": "RETURNING"}.get(conv["outcome"])
        phase = "WRITING" if writing else settled or "AWAITING_CUSTOMER"
        conversations.update(conn, cid, phase=phase, desk_reason=None, open_question=None, unsure_count=0,
                             stop_check=False, draft={})  # fmt: skip
        if phase == "AWAITING_CUSTOMER":
            jobs.schedule(conn, "silent_handoff", now + timedelta(minutes=ctx.settings.handoff_min), cid)
