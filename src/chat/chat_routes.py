"""The customer's web chat: one page, and the two calls it makes. The token in the address is the only key."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from chat import templates
from core import conversations

WEB = Path(__file__).parent / "web"
FILES = {"chat.css": "text/css", "chat.js": "text/javascript"}
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
}
PAGE_TEXT = ("page_title", "page_type", "page_send", "page_failed")


class Say(BaseModel):
    text: str = Field(min_length=1)
    client_id: str | None = Field(default=None, max_length=64, pattern=r"^[\w-]+$")


def build(ctx) -> APIRouter:
    router = APIRouter()

    def chat_of(token: str) -> dict:
        with ctx.db.tx() as conn:
            conv = conversations.by_token(conn, token) if token.isascii() and token.isprintable() else None
        if conv is None:
            raise HTTPException(404, "this chat does not exist")
        return conv

    @router.get("/c/{token}")
    def page(token: str) -> FileResponse:
        chat_of(token)
        return FileResponse(WEB / "chat.html", media_type="text/html", headers=HEADERS)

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
                """SELECT seq, sender, body, language, options, client_id, created_at FROM message
                   WHERE conversation_id = %s AND seq > %s ORDER BY seq LIMIT 200""",
                (conv["id"], max(0, min(after, 2**31 - 1))),
            ).fetchall()
            brand = conversations.ndr_of(conn, conv["id"])["brand"]
        text = templates.FILES[conv["language"]].TEXT
        body = {
            "messages": [_shown(r) for r in rows],
            "brand": brand or "",
            "language": conv["language"],
            "text": {name.removeprefix("page_"): text[name] for name in PAGE_TEXT},
        }
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @router.post("/api/chat/{token}/messages")
    def write(token: str, say: Say) -> JSONResponse:
        conv = chat_of(token)
        if not say.text.strip():
            raise HTTPException(422, "empty message")
        ctx.chat.handle_customer_message(conv["id"], say.text, say.client_id)
        return JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})

    return router


def _shown(row: dict) -> dict:
    """Operators are shown as the team, without their name."""
    who = {"customer": "customer", "bot": "bot"}.get(row["sender"], "team")
    return {
        "seq": row["seq"], "from": who, "text": row["body"], "language": row["language"], "options": row["options"],
        "client_id": row["client_id"], "at": row["created_at"].isoformat(),
    }  # fmt: skip
