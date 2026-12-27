"""Every /ops route. All of /ops/api needs a login, and the override report needs a manager."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from typing import Annotated
from urllib.parse import parse_qs
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from console import (
    actions,
    calling,
    labels,
    metrics,
    overrides,
    people,
    purge,
    queries,
    takeover,
    teamwork,
    timeline,
    trouble,
    videos,
)
from console.auth import (
    COOKIE,
    LIFETIME,
    PERSONAS,
    Session,
    Throttle,
    check_password,
    clean_email,
    client_of,
    current,
    end,
    guards,
    is_local,
    sign,
)
from core import calls, dates, events
from core.context import Context
from core.origin import same_origin
from core.types import Op, WholeText

WEB = Path(__file__).parent / "web"
ASSETS = {"example.json": "application/json", "app.js": "text/javascript", "app.css": "text/css", "icon.svg": "image/svg+xml"}
BODY_MAX = 4096  # the login form
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}


class Switch(BaseModel):
    allowed: bool


class Epoch(BaseModel):
    epoch: int  # the chat's owner_epoch as the operator saw it


class Ending(Epoch):
    happened: str | None = None  # one of words.HAPPENED
    seen: int | None = None  # the number of the last message on the operator's page


class Message(Epoch):
    text: WholeText = Field(max_length=20_000)
    sure: bool = False  # the second click after "Are you sure?"


class Booking(Epoch):
    op: Op
    payload: dict = Field(default_factory=dict)
    agreed: bool = False


class Note(BaseModel):
    text: str = Field(max_length=20_000)


class PassOn(Epoch):
    to: str | None = Field(None, max_length=100)  # a colleague's name. None: whoever takes it first
    note: str = Field("", max_length=20_000)


class Reopen(Epoch):
    reason: str = Field(max_length=20_000)


class Person(BaseModel):
    email: str = Field(max_length=200)
    blocked: bool | None = None
    admin: bool | None = None


class Undo(BaseModel):
    reason: str = Field(max_length=300)
    asked: bool = False  # the customer asked for it


class Answer(BaseModel):
    sdp: str = Field(max_length=calls.MAX_TEXT)


class Ended(BaseModel):
    failed: bool = False


class Override(BaseModel):
    seen: int | None = None  # as in Ending


class Flag(BaseModel):
    seq: int | None = None
    wrong: bool = True  # false takes the mark back


class Label(BaseModel):
    act: str
    day: str | None = None
    slot: str | None = None


def _page(page: str, status: int = 200, error: str = "", retry: int = 0, name: str = "", skip: str = "") -> HTMLResponse:
    html = (WEB / page).read_text(encoding="utf-8")
    html = html.replace("<!--error-->", error).replace("<!--reviewer-->", skip)  # only fixed words go in
    if name:  # a person who mistyped the password need not type the address again
        html = html.replace('name="email"', f'name="email" value="{escape(name)}"', 1)
    headers = {**HEADERS, **({"Retry-After": str(retry)} if retry else {})}
    return HTMLResponse(html, status_code=status, headers=headers)


async def _form(request: Request) -> dict[str, str]:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > BODY_MAX:
            raise HTTPException(413, "Too large")
    return {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}


def router(ctx: Context) -> APIRouter:
    if ctx.settings.admin_email and clean_email(ctx.settings.admin_email) != ctx.settings.admin_email:
        raise SystemExit("ADMIN_EMAIL must be one address that ends in @dellivery.com")
    logged_in, manager = guards(ctx)
    Who = Annotated[Session, Depends(logged_in)]  # the person asking
    Boss = Annotated[Session, Depends(manager)]
    throttle = Throttle()
    skip = (WEB / "reviewer.html").read_text(encoding="utf-8") if ctx.settings.reviewer_login else ""

    def login_page(*args, **kw) -> HTMLResponse:
        return _page("login.html", *args, skip=skip.replace("<!--videos-->", videos.link()), **kw)

    @asynccontextmanager
    async def lifespan(_) -> AsyncIterator[None]:
        await run_in_threadpool(purge.ensure_scheduled, ctx)  # the app has opened the database by now
        await run_in_threadpool(takeover.ensure_scheduled, ctx)
        yield

    pages = APIRouter(lifespan=lifespan)
    api = APIRouter(prefix="/ops/api", dependencies=[Depends(logged_in)])

    # ---- pages and login
    @pages.get("/ops")
    def home(request: Request) -> Response:
        if current(ctx, request):
            return _page("app.html")
        safe = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
        if not safe and not is_local(request):  # the browser would throw the login away without a word
            return login_page(error="Open this page with https:// in front. Nobody can log in without it.")
        said = "You were logged out. Log in again, and you go on where you were."
        return login_page(error=said if "again" in request.query_params else "")

    @pages.get("/ops/login")
    @pages.get("/ops/logout")
    def lost() -> Response:
        """Somebody opened a form's address by hand, or reloaded after a wrong password."""
        return RedirectResponse("/ops", status_code=303)

    @pages.get("/ops/static/{name}")
    def asset(name: str) -> Response:
        if name not in ASSETS:
            raise HTTPException(404, "Not found")
        return Response((WEB / name).read_bytes(), media_type=ASSETS[name], headers=HEADERS)

    def try_password(address: str, email: str, password: str) -> tuple[str | None, int]:
        """(role, seconds to wait). One at a time, so parallel guesses cannot slip past the count."""
        with throttle.lock:
            now = ctx.clock.now()
            wait = throttle.wait(address, email, now)
            if wait:
                return None, wait
            role = check_password(ctx, password)
            if role:
                throttle.passed(address, email)
            else:
                throttle.failed(address, email, now)
            return role, 0

    def may_enter(email: str) -> bool:
        with ctx.db.tx() as conn:
            if people.blocked(conn, email):
                return False
        people.seen(ctx, email)
        return True

    def enter(request: Request, session: Session) -> Response:
        response = RedirectResponse("/ops", status_code=303)
        response.set_cookie(
            COOKIE,
            sign(ctx, session),
            max_age=int(LIFETIME.total_seconds()),
            path="/ops",
            httponly=True,
            samesite="strict",
            secure=not is_local(request),
        )
        return response

    if ctx.settings.reviewer_login:

        @pages.post("/ops/persona")
        def persona(request: Request, form: Annotated[dict, Depends(_form)]) -> Response:
            """Enters the desk as somebody invented, without a password. The customer is in chat/reviewer.py."""
            if not same_origin(request):
                raise HTTPException(403, "This request came from another site.")
            role = form.get("persona", "")
            if role not in PERSONAS:
                raise HTTPException(422, "No such persona")
            if not may_enter(PERSONAS[role]):
                return login_page(403, "This persona is blocked. Ask an admin of the desk.")
            if current(ctx, request):
                end(ctx, request.cookies[COOKIE])
            return enter(request, Session(PERSONAS[role], role))

    @pages.post("/ops/login")
    async def login(request: Request) -> Response:
        if not same_origin(request):
            raise HTTPException(403, "This request came from another site.")
        form = await _form(request)
        email, password = (form.get(k, "") for k in ("email", "password"))
        email = clean_email(email)
        if not email:
            return login_page(422, "Use your address that ends in @dellivery.com.")
        role, wait = await run_in_threadpool(try_password, client_of(request), email, password)
        if wait:
            return login_page(429, f"Too many wrong passwords. Try again in {wait} seconds.", wait, email)
        if not role:
            return login_page(401, "That password is not right.", name=email)
        if not await run_in_threadpool(may_enter, email):  # said only to somebody who knows the password
            return login_page(403, "This address is blocked. Ask an admin of the desk.", name=email)
        return enter(request, Session(email, role))

    @pages.post("/ops/logout")
    def logout(request: Request) -> Response:
        if not same_origin(request):
            raise HTTPException(403, "This request came from another site.")
        if current(ctx, request):
            end(ctx, request.cookies[COOKIE])
        response = RedirectResponse("/ops", status_code=303)
        response.delete_cookie(COOKIE, path="/ops")
        return response

    # ---- reads
    @api.get("/conversations")
    def conversations_list(
        session: Who,
        state: str = "",
        desk_reason: str = "",
        failure_reason: str = "",
        brand: str = "",
        language: str = "",
        mode: str = "",
        find: str = "",
        who: str = "",
        page: int = 1,
    ) -> dict:
        if who == "start":  # a page that has just opened: an operator takes cases, a manager looks at all of them
            who = "all" if session.manager else "free"
        filters = {
            "state": state,
            "desk_reason": desk_reason,
            "failure_reason": failure_reason,
            "brand": brand,
            "language": language,
            "mode": mode if mode in ("live", "test") else "",
            "find": find.replace("\0", "").strip()[:60],
            "who": who if who in ("free", "mine", "waits") else "",
        }
        late = dates.desk_minutes_ago(ctx.clock.now(), ctx.settings.desk_overdue_min, ctx.settings.desk_hours)
        with ctx.db.tx() as conn:
            return {
                **queries.chat_list(ctx, conn, filters, page, session.actor, late),
                "who": filters["who"] or "all",
                "options": queries.options(conn),
                "me": {
                    "name": session.name, "role": session.role, "email": session.email,
                    "admin": people.is_admin(ctx, conn, session),
                    "reviewer": ctx.settings.reviewer_login,
                },  # fmt: skip
                "my_stops": queries.my_stops(conn, session),
                "calls": queries.ringing(conn, session, ctx.clock.now()),
                "unseen_overrides": overrides.unseen(conn) if session.manager else 0,
                "trouble": trouble.trouble(ctx, conn),
                "now": ctx.clock.now().isoformat(),
            }

    @api.get("/conversations/{conversation_id}")
    def conversation(conversation_id: UUID, session: Who, opened: bool = False) -> dict:
        with ctx.db.tx() as conn:
            found = queries.view(ctx, conn, conversation_id, session)
            if found is None:
                raise HTTPException(404, "No such chat.")
            if opened:  # once in ten minutes is enough to know who looked
                now = ctx.clock.now()
                if not conn.execute(
                    """SELECT 1 FROM event WHERE conversation_id = %s AND kind = 'chat_opened' AND actor = %s
                       AND at > %s - interval '10 minutes'""",
                    (conversation_id, session.actor, now),
                ).fetchone():
                    events.record(conn, "chat_opened", now, conversation_id, actor=session.actor)
        return found

    @api.get("/conversations/{conversation_id}/timeline")
    def conversation_timeline(conversation_id: UUID) -> dict:
        return timeline.timeline(ctx, conversation_id)

    @api.get("/metrics")
    def all_metrics() -> dict:
        with ctx.db.tx() as conn:
            return metrics.metrics(ctx, conn)

    # ---- operator actions
    @api.post("/conversations/{conversation_id}/takeover")
    def take_over(conversation_id: UUID, body: Epoch, session: Who) -> dict:
        return takeover.take_over(ctx, session, conversation_id, body.epoch)

    @api.post("/conversations/{conversation_id}/handback")
    def hand_back(conversation_id: UUID, body: Ending, session: Who) -> dict:
        return takeover.hand_back(ctx, session, conversation_id, body.epoch, body.happened, body.seen)

    @api.post("/conversations/{conversation_id}/close")
    def close(conversation_id: UUID, body: Ending, session: Who) -> dict:
        return takeover.close(ctx, session, conversation_id, body.epoch, body.happened, body.seen)

    @api.post("/conversations/{conversation_id}/opt-out")
    def opt_out(conversation_id: UUID, session: Who) -> dict:
        return takeover.opt_out(ctx, session, conversation_id)

    @api.post("/conversations/{conversation_id}/undo-opt-out")
    def undo_opt_out(conversation_id: UUID, body: Undo, session: Boss) -> dict:
        return takeover.undo_stop(ctx, session, conversation_id, body.reason, body.asked)

    @api.post("/conversations/{conversation_id}/stop-override")
    def stop_override(conversation_id: UUID, session: Who, body: Override | None = None) -> dict:
        return takeover.override_stop(ctx, session, conversation_id, body.seen if body else None)

    @api.post("/conversations/{conversation_id}/messages")
    def send_message(conversation_id: UUID, body: Message, session: Who) -> dict:
        return actions.send(ctx, session, conversation_id, body.text, body.epoch, body.sure)

    @api.post("/conversations/{conversation_id}/actions")
    def book(conversation_id: UUID, body: Booking, session: Who) -> dict:
        return actions.book(ctx, session, conversation_id, body.op, body.payload, body.agreed, body.epoch)

    @api.post("/conversations/{conversation_id}/recheck")
    def recheck(conversation_id: UUID, body: Epoch, session: Who) -> dict:
        return actions.recheck(ctx, session, conversation_id, body.epoch)

    @api.post("/conversations/{conversation_id}/flag")
    def flag(conversation_id: UUID, body: Flag, session: Who) -> dict:
        return actions.flag(ctx, session, conversation_id, body.seq, body.wrong)

    # ---- among colleagues
    @api.post("/conversations/{conversation_id}/notes")
    def add_note(conversation_id: UUID, body: Note, session: Who) -> dict:
        return teamwork.note(ctx, session, conversation_id, body.text)

    @api.post("/conversations/{conversation_id}/pass")
    def pass_on(conversation_id: UUID, body: PassOn, session: Who) -> dict:
        return teamwork.pass_on(ctx, session, conversation_id, body.epoch, body.to, body.note)

    @api.post("/conversations/{conversation_id}/reopen")
    def reopen(conversation_id: UUID, body: Reopen, session: Who) -> dict:
        return teamwork.reopen(ctx, session, conversation_id, body.epoch, body.reason)

    @api.post("/conversations/{conversation_id}/phone")
    def phone(conversation_id: UUID, session: Who, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        return teamwork.phone(ctx, session, conversation_id)

    # ---- checking the reader
    @api.get("/readings")
    def readings() -> dict:
        with ctx.db.tx() as conn:
            return labels.queue(conn)

    @api.post("/readings/{message_id}/label")
    def label(message_id: UUID, body: Label, session: Who) -> dict:
        return labels.label(ctx, session, message_id, body.act, body.day, body.slot)

    # ---- the override report, managers only
    @api.get("/overrides", dependencies=[Depends(manager)])
    def override_report() -> dict:
        with ctx.db.tx() as conn:
            return overrides.report(conn)

    # ---- who may use the desk, admins only
    @api.get("/people")
    def people_list(session: Who) -> dict:
        return people.listed(ctx, session)

    @api.post("/people")
    def people_change(body: Person, session: Who) -> dict:
        return people.change(ctx, session, body.email, body.blocked, body.admin)

    # ---- audio calls
    @api.get("/calls/{call_id}")
    def call_look(call_id: UUID) -> dict:
        return calling.look(ctx, call_id)

    @api.post("/conversations/{conversation_id}/calls/{call_id}/answer")
    def call_answer(conversation_id: UUID, call_id: UUID, body: Answer, session: Who) -> dict:
        return calling.answer(ctx, session, conversation_id, call_id, body.sdp)

    @api.post("/conversations/{conversation_id}/calls/{call_id}/beat")
    def call_beat(conversation_id: UUID, call_id: UUID, session: Who) -> dict:
        return calling.beat(ctx, session, conversation_id, call_id)

    @api.post("/conversations/{conversation_id}/calls/{call_id}/end")
    def call_end(conversation_id: UUID, call_id: UUID, body: Ended, session: Who) -> dict:
        return calling.end(ctx, session, conversation_id, call_id, body.failed)

    @api.post("/override-switch")
    def override_switch(body: Switch, session: Boss) -> dict:
        return overrides.switch(ctx, session, body.allowed)

    @api.post("/overrides/{override_id}/seen")
    def override_seen(override_id: UUID, session: Boss) -> dict:
        return overrides.mark_seen(ctx, session, override_id)

    pages.include_router(api)
    pages.include_router(videos.router(ctx, HEADERS))
    return pages
