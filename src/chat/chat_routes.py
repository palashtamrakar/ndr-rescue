"""The customer's web chat: one page, its messages and its audio calls. The token in the address is the only key."""

import re
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from chat import slip, templates
from core import calls, conversations
from core.types import WholeText

WEB = Path(__file__).parent / "web"
FILES = {"chat.css": "text/css", "chat.js": "text/javascript"}
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src data:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
}
NO_STORE = {"Cache-Control": "no-store"}
PAGE_TEXT = ("page_title", "page_type", "page_send", "page_failed", "page_offline", "page_closed", "page_call", "page_call_wait", "page_call_on",
             "page_call_end", "page_call_missed", "page_call_over", "page_call_mic", "page_call_failed", "page_team", "page_else",
             "page_language", "safety", "opt_pay_online")  # fmt: skip


class Say(BaseModel):
    text: WholeText = Field(min_length=1)
    client_id: str | None = Field(default=None, max_length=64, pattern=r"^[\w-]+$")
    seen: int | None = Field(default=None, ge=0, le=2**31 - 1)  # the newest message the page showed


class Choose(BaseModel):
    language: Literal["en", "hi", "hinglish", "ta", "tanglish"]


class Offer(BaseModel):
    sdp: str = Field(max_length=calls.MAX_TEXT)


class Ended(BaseModel):
    failed: bool = False


def build(ctx) -> APIRouter:
    router = APIRouter()
    headers = dict(HEADERS)
    if ctx.settings.reviewer_login:  # the menu to change the persona is a form
        headers["Content-Security-Policy"] = HEADERS["Content-Security-Policy"].replace("form-action 'none'", "form-action 'self'")

    def chat_of(token: str) -> dict:
        with ctx.db.tx() as conn:
            conv = conversations.by_token(conn, token) if token.isascii() and token.isprintable() else None
        if conv is None:
            raise HTTPException(404, "this chat does not exist")
        return conv

    @router.get("/c")
    @router.get("/c/")
    @router.get("/c/{token}")
    def page(token: str = "") -> Response:
        try:
            chat_of(token)
        except HTTPException:
            whole = re.sub(r"[^\w-]+$", "", token)  # a full stop or a bracket that came along when it was copied
            if whole != token:
                return RedirectResponse(f"/c/{whole}", headers=HEADERS)
            return FileResponse(WEB / "gone.html", 404, media_type="text/html", headers=HEADERS)
        return FileResponse(WEB / "chat.html", media_type="text/html", headers=headers)

    @router.get("/chat-web/{name}")
    def file(name: str) -> FileResponse:
        if name not in FILES:
            raise HTTPException(404)
        return FileResponse(WEB / name, media_type=FILES[name], headers={"Cache-Control": "no-cache"})

    @router.get("/api/chat/{token}/messages")
    def read(token: str, after: int = 0) -> JSONResponse:
        conv = chat_of(token)
        with ctx.db.tx() as conn:
            rows = conn.execute(
                """SELECT seq, sender, body, template_id, language, options, client_id, created_at FROM message
                   WHERE conversation_id = %s AND seq > %s ORDER BY seq LIMIT 200""",
                (conv["id"], max(0, min(after, 2**31 - 1))),
            ).fetchall()
            ndr = conversations.ndr_of(conn, conv["id"])
            facts = ctx.chat._facts(conv, ndr)
            parcel, ask = slip.slip(ctx.chat, conn, conv, ndr), slip.ask(ctx.chat, conn, conv, ndr, facts)
            may_call = ctx.settings.calls_enabled and conversations.may_talk(conn, conv)
        text = templates.FILES[conv["language"]].TEXT
        body = {
            "messages": [_shown(r, facts, ndr) for r in rows],
            "parcel": parcel,
            "ask": ask,  # how the newest message can be answered, besides by typing
            "help": slip.help_after(conv),
            "language": conv["language"],
            "languages": slip.languages(ctx.chat, ndr),
            "text": {name.removeprefix("page_"): text[name] for name in PAGE_TEXT},
            "call": {"servers": ctx.settings.ice_servers} if may_call else None,
            "reviewer": ctx.settings.reviewer_login and conv["mode"] == "eval",  # shows the menu of personas
            "closed": conv["suppressed"],  # after a STOP nobody answers, so the page says so
        }
        return JSONResponse(body, headers=NO_STORE)

    @router.post("/api/chat/{token}/messages")
    def write(token: str, say: Say) -> JSONResponse:
        conv = chat_of(token)
        if not say.text.strip():
            raise HTTPException(422, "empty message")
        ctx.chat.handle_customer_message(conv["id"], say.text, say.client_id, seen=say.seen)
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @router.post("/api/chat/{token}/language")
    def language(token: str, choose: Choose) -> JSONResponse:
        ctx.chat.choose_language(chat_of(token)["id"], choose.language)
        return JSONResponse({"ok": True}, headers=NO_STORE)

    @router.post("/api/chat/{token}/call")
    def ring(token: str, offer: Offer) -> JSONResponse:
        conv = chat_of(token)
        if not calls.usable(offer.sdp):
            raise HTTPException(422, "not an audio call")
        now = ctx.clock.now()
        with ctx.db.tx() as conn:
            if calls.started_lately(conn, conv["id"], now) >= calls.HOURLY:
                raise HTTPException(429, "too many calls")
            call_id = ctx.settings.calls_enabled and conversations.start_call(
                conn, conv["id"], offer.sdp, now
            )
        if not call_id:
            raise HTTPException(409, "calls are closed in this chat")
        return JSONResponse({"id": str(call_id)}, headers=NO_STORE)

    @router.post("/api/chat/{token}/call/{call_id}/beat")
    def beat(token: str, call_id: UUID) -> JSONResponse:
        """The page asks every second or so. The desk's name is never in the answer."""
        conv = chat_of(token)
        with ctx.db.tx() as conn:
            call = calls.beat(conn, conv["id"], call_id, "customer", ctx.clock.now())
        if call is None:
            raise HTTPException(404, "no such call")
        body = {"state": call["state"], "answer": call["answer"], "missed": call["ended_why"] == "missed"}
        return JSONResponse(body, headers=NO_STORE)

    @router.post("/api/chat/{token}/call/{call_id}/end")
    def hang_up(token: str, call_id: UUID, ended: Ended) -> JSONResponse:
        conv = chat_of(token)
        with ctx.db.tx() as conn:
            conversations.lock(conn, conv["id"])
            why = "failed" if ended.failed else "customer"
            calls.end(conn, conv["id"], why, ctx.clock.now(), "customer", call_id)
        return JSONResponse({"ok": True}, headers=NO_STORE)

    return router


def _shown(row: dict, facts: templates.Facts, ndr: dict) -> dict:
    """Operators are shown as the team, without their name."""
    who = {"customer": "customer", "bot": "bot"}.get(row["sender"], "team")
    text = slip.without_list(row["body"], row["options"])
    if row["template_id"] == "opener":
        text = slip.without_label(text, facts, ndr)
    return {
        "seq": row["seq"], "from": who, "text": text,
        "language": row["language"], "options": row["options"], "client_id": row["client_id"],
        "at": row["created_at"].isoformat(),
    }  # fmt: skip
