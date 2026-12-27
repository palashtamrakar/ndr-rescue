"""The customer persona for reviewers of the demo, only when REVIEWER_LOGIN is true. One click opens a test chat on a
parcel whose delivery failed. It is the same kind of chat as in the test routes: the desk sees it, marked as a test,
and what the reviewer books really goes to the courier system of our own key."""

import threading
import time
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from chat.eval_routes import _open_chat, _read
from core import conversations
from core.origin import same_origin

COOKIE = "reviewer_chat"  # the chat this browser had last, so that changing the persona and back keeps it
PLACES = 4  # at the same time
A_MINUTE = 6  # new chats. Each costs calls that real chats need too
TRIES = 3  # parcels, until one is still open
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; font-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'",
}
NO_PARCEL = Path(__file__).parent / "web" / "no_parcel.html"


def build(ctx) -> APIRouter:
    router, places = APIRouter(), threading.BoundedSemaphore(PLACES)

    @router.post("/reviewer/customer")
    def customer(request: Request, new: bool = False) -> Response:
        if not same_origin(request):
            raise HTTPException(403, "This request came from another site.")
        token = None if new else _kept(ctx, request.cookies.get(COOKIE))
        if not token and places.acquire(blocking=False):
            try:
                token = _new(ctx)
            finally:
                places.release()
        if not token:
            return FileResponse(NO_PARCEL, 503, media_type="text/html", headers=HEADERS)
        response = RedirectResponse(f"/c/{token}", 303, headers=HEADERS)
        safe = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
        response.set_cookie(
            COOKIE, token, max_age=12 * 3600, path="/reviewer", httponly=True, samesite="strict", secure=safe
        )
        return response

    return router


def _kept(ctx, token: str | None) -> str | None:
    if not token or not token.isascii() or not token.isprintable():
        return None
    with ctx.db.tx() as conn:
        conv = conversations.by_token(conn, token)
    return token if conv and conv["mode"] == "eval" and not conv["suppressed"] else None


def _new(ctx) -> str | None:
    """A test chat on one of our open parcels, best one that nobody has tried yet."""
    tenant, now = ctx.box.tenant_ref(ctx.settings.tms_api_key), ctx.clock.now()
    deadline = time.monotonic() + ctx.settings.turn_deadline_s
    with ctx.db.tx() as conn:
        lately = conn.execute(
            "SELECT count(*) AS n FROM conversation WHERE tenant_ref = %s AND mode = 'eval' AND created_at > %s",
            (tenant, now - timedelta(minutes=1)),
        ).fetchone()["n"]
        if lately >= A_MINUTE:
            return None
        rows = conn.execute(
            """SELECT awb FROM ndr_event e WHERE tenant_ref = %s
                 AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ndr_event_id = e.id
                                 AND (c.suppressed OR c.outcome IS NOT NULL))
               ORDER BY EXISTS (SELECT 1 FROM conversation c WHERE c.ndr_event_id = e.id AND c.mode = 'eval'
                                AND c.last_customer_message_at IS NOT NULL), random() LIMIT %s""",
            (tenant, TRIES),
        ).fetchall()
    for awb in [r["awb"] for r in rows]:
        try:
            ndr, ship = _read(ctx, tenant, awb, deadline)
        except HTTPException:  # gone, or the courier system does not answer
            continue
        if ndr and ndr.status == "open" and ship.status == "NDR":
            cid = _open_chat(ctx, tenant, awb, ndr, ship)
            ctx.chat.start(cid)
            return _token(ctx, cid)
    return None


def _token(ctx, cid: UUID) -> str:
    with ctx.db.tx() as conn:
        return conversations.get(conn, cid)["public_token"]
