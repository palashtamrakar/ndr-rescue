"""The desk's side of an audio call: look at the one that rings, answer it, stay on it, hang up."""

from uuid import UUID

from fastapi import HTTPException

from console import words
from console.auth import Session
from core import calls, conversations
from core.context import Context


def look(ctx: Context, call_id: UUID) -> dict:
    """What a browser needs before it can answer."""
    with ctx.db.tx() as conn:
        call = calls.get(conn, call_id)
    if call is None or call["state"] != "ringing":
        raise HTTPException(409, "This call is no longer ringing.")
    return {"offer": call["offer"], "servers": ctx.settings.ice_servers}


def answer(ctx: Context, session: Session, conversation_id: UUID, call_id: UUID, sdp: str) -> dict:
    """The first to answer gets the call and the chat."""
    if not calls.usable(sdp):
        raise HTTPException(422, "That is not an audio call.")
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        if conversations.get(conn, conversation_id) is None:
            raise HTTPException(404, "No such chat.")
        if conversations.answer_call(conn, conversation_id, call_id, sdp, session.actor, now):
            return {"ok": True}
        conv, call = conversations.get(conn, conversation_id), calls.current(conn, conversation_id)
    if call and call["id"] == call_id and conv["owner"] not in ("bot", session.actor):
        raise HTTPException(409, f"{words.person(conv['owner'])} has this chat, so only they can answer.")
    raise HTTPException(409, "This call is no longer ringing.")


def beat(ctx: Context, session: Session, conversation_id: UUID, call_id: UUID) -> dict:
    with ctx.db.tx() as conn:
        _my_call(calls.get(conn, call_id), session, conversation_id)
        call = calls.beat(conn, conversation_id, call_id, "operator", ctx.clock.now())
    return {"state": call["state"], "why": call["ended_why"]}


def end(ctx: Context, session: Session, conversation_id: UUID, call_id: UUID, failed: bool) -> dict:
    with ctx.db.tx() as conn:
        conversations.lock(conn, conversation_id)
        _my_call(calls.get(conn, call_id), session, conversation_id)
        why = "failed" if failed else "operator"
        calls.end(conn, conversation_id, why, ctx.clock.now(), session.actor, call_id)
    return {"ok": True}


def _my_call(call: dict | None, session: Session, conversation_id: UUID) -> None:
    if call is None or call["conversation_id"] != conversation_id or call["answered_by"] != session.actor:
        raise HTTPException(404, "You are not on this call.")
