"""STOP, "maybe STOP", and messages that arrive while a person runs the chat. None of this waits for the lease."""

import time
from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from chat import readings, templates
from core import conversations, events, handoffs, jobs, messages, proposals
from core.types import Reading, TurnResult

OPT_OUT_CALL_S = 15  # if the TMS does not answer in time, the courier part keeps trying in the background


def gate(chat, conversation_id: UUID, reading: Reading, message_id: UUID) -> TurnResult | None:
    """Steps 3 to 6 of one message. None means the bot may answer it."""
    ctx = chat.ctx
    with ctx.db.tx() as conn:
        conv = conversations.lock(conn, conversation_id, person=reading["status"] == "stop")
        result = _gate(ctx, conn, conv, reading, ctx.clock.now())
        if result:
            readings.finish(conn, message_id, result.action_taken)
    if result and result.action_taken == "opted_out":
        _tell_the_tms(ctx, conversation_id)
    return result


def _gate(ctx, conn: Connection, conv: dict, reading: Reading, now: datetime) -> TurnResult | None:
    status, conversation_id = reading["status"], conv["id"]
    if conv["suppressed"]:
        return TurnResult([], conv["phase"])
    ask_first = status != "stop" or conversations.override_allowed(conn)
    if conv["owner"] != "bot" and ask_first:
        return _while_a_person_runs_it(ctx, conn, conv, reading, now)
    if status == "stop":
        return _close(ctx, conn, conversation_id, "customer")
    if conv["stop_check"]:
        return TurnResult([], conv["phase"])
    if status != "pause":
        return _only_people(ctx, conn, conv, now) if conversations.stop_undone(conn, conv) else None
    proposals.void_current(conn, conversation_id)
    conversations.update(conn, conversation_id, open_question=None)
    handoffs.open(conn, conversation_id, "stop_check", now)
    flag(conn, conversation_id, now)
    return TurnResult([], "NEEDS_DESK", "paused")


def _while_a_person_runs_it(ctx, conn: Connection, conv: dict, reading: Reading, now: datetime) -> TurnResult:
    if reading["status"] == "stop":  # the operator gets a pop-up and 10 seconds
        conversations.request_stop(conn, conv["id"], now, ctx.settings.stop_popup_s)
        return TurnResult([], conv["phase"], "paused")
    if reading["status"] == "pause" or reading["stop_hint"]:  # a banner, with no timer
        if not conv["stop_check"]:
            flag(conn, conv["id"], now)
        return TurnResult([], conv["phase"], "paused")
    if conv["mode"] != "eval" or held(conn, conv["id"]) or conversations.maybe_stop(conn, conv):
        return TurnResult([], conv["phase"])
    text = templates.handover(conv["language"], messages.HOLDING, ctx.settings.desk_hours)
    sent = messages.send(conn, conv["id"], text, now, template_id=messages.HOLDING, language=conv["language"])
    return TurnResult([sent] if sent else [], conv["phase"])


def _only_people(ctx, conn: Connection, conv: dict, now: datetime) -> TurnResult:
    """A manager took a STOP back, and the courier refuses every change since. So a person answers, and we say that once."""
    new = not handoffs.reasons(conn, conv["id"])
    handoffs.open(conn, conv["id"], "asked_human", now)
    if not new:
        return TurnResult([], "NEEDS_DESK")
    text = templates.handover(conv["language"], "desk_human", ctx.settings.desk_hours)
    sent = messages.send(conn, conv["id"], text, now, template_id="desk_human", language=conv["language"])
    return TurnResult([sent] if sent else [], "NEEDS_DESK", "handed_over")


def held(conn: Connection, conversation_id: UUID) -> bool:
    """Was the holding line sent since a person was last asked for, or last took over?"""
    row = conn.execute(
        """SELECT 1 FROM message WHERE conversation_id = %(id)s AND template_id = %(holding)s AND created_at >= greatest(
             (SELECT max(created_at) FROM handoff WHERE conversation_id = %(id)s AND closed_at IS NULL),
             (SELECT max(at) FROM event WHERE conversation_id = %(id)s AND kind = 'taken_over')) LIMIT 1""",
        {"id": conversation_id, "holding": messages.HOLDING},
    ).fetchone()
    return row is not None


def flag(conn: Connection, conversation_id: UUID, now: datetime) -> None:
    """Maybe STOP: the bot stays silent until a person has looked."""
    conversations.update(conn, conversation_id, stop_check=True)
    events.record(conn, "stop_check", now, conversation_id)


def opt_out(
    chat, conversation_id: UUID, by: str, only_if_asked: bool = False, tell_now: bool = True
) -> TurnResult:
    """STOP. One confirmation, once, then nothing. `only_if_asked` is for the pop-up timer: an operator who
    clicked Override a moment earlier wins. The timer also leaves the call to the courier to a job, so that a slow
    courier does not hold up the next pop-up."""
    with chat.ctx.db.tx() as conn:
        conv = conversations.lock(conn, conversation_id, person=True)
        if conv["suppressed"] or only_if_asked and conv["stop_requested_at"] is None:
            return TurnResult([], conv["phase"])
        result = _close(chat.ctx, conn, conversation_id, by)
        if not tell_now:
            jobs.schedule(conn, "opt_out_send", chat.ctx.clock.now(), conversation_id, priority=0)
    if tell_now:
        _tell_the_tms(chat.ctx, conversation_id)
    return result


def _close(ctx, conn: Connection, conversation_id: UUID, by: str) -> TurnResult:
    silence(ctx, conn, conversation_id, by)
    lang = conversations.get(conn, conversation_id)["language"]
    text = templates.FILES[lang].TEXT[messages.STOP_REPLY]
    now = ctx.clock.now()
    sent = messages.send(conn, conversation_id, text, now, template_id=messages.STOP_REPLY, language=lang)
    return TurnResult([sent] if sent else [], "OPTED_OUT", "opted_out")


def _tell_the_tms(ctx, conversation_id: UUID) -> None:
    ctx.courier.send_opt_out(conversation_id, time.monotonic() + OPT_OUT_CALL_S)


def silence(ctx, conn: Connection, conversation_id: UUID, by: str) -> bool:
    """Opts the customer out on our side, without a message. Used alone when the TMS already knows."""
    now, scope = ctx.clock.now(), ctx.settings.opt_out_scope
    return conversations.suppress(conn, conversation_id, by, now, scope)


def popup_over(chat, job: dict) -> datetime | None:
    """The `stop_popup` job. Nobody clicked in time, so the customer's STOP is obeyed."""
    with chat.ctx.db.tx() as conn:
        asked = conversations.get(conn, job["conversation_id"])["stop_requested_at"]
    if asked is None:
        return None
    due = asked + timedelta(seconds=chat.ctx.settings.stop_popup_s)
    if chat.ctx.clock.now() < due:
        return due
    opt_out(chat, job["conversation_id"], "timer", only_if_asked=True, tell_now=False)
    return None
