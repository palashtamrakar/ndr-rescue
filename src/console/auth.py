"""Logins. An email address at our domain plus a shared password for operators, another shared password for managers.

This is a login for a demo. The address is typed by the person, and nothing proves that it is theirs. Real sign-on is
needed before real customer data. `check_password` is the only place a password is checked.
"""

import base64
import binascii
import hashlib
import ipaddress
import json
import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from core import notes
from core.context import Context

COOKIE = "ops_session"
LIFETIME = timedelta(hours=12)
# Plain letters only, so that a lookalike such as a Cyrillic "а" is refused. No "+": it would be a second address of the
# same person, and blocking one would not block the other.
EMAIL = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,48}[a-z0-9])?@dellivery\.com")


def clean_email(raw: str) -> str | None:
    """The address in small letters, or None if it does not end in exactly @dellivery.com."""
    email = (raw or "").strip(" \t")
    return email.lower() if email.isascii() and EMAIL.fullmatch(email.lower()) else None


def name_of(email: str) -> str:
    """fatima.k@dellivery.com is Fatima.k. No two addresses give the same name, so no two people share a chat."""
    name = email.partition("@")[0]
    return name[:1].upper() + name[1:]


@dataclass(frozen=True, slots=True)
class Session:
    email: str
    role: str  # operator | manager

    @property
    def name(self) -> str:
        return name_of(self.email)

    @property
    def actor(self) -> str:
        """How this person is written down as the owner of a chat and as the sender of a message."""
        return f"human:{self.name}"

    @property
    def manager(self) -> bool:
        return self.role == "manager"


def check_password(ctx: Context, password: str) -> str | None:
    """The role that this password opens, or None. If both passwords are set to the same value, nobody gets
    the manager role, so operators can never open the override report by mistake."""
    s = ctx.settings
    if ctx.box.same(password, s.manager_password) and s.manager_password != s.ops_password:
        return "manager"
    if ctx.box.same(password, s.ops_password):
        return "operator"
    return None


class Throttle:
    """Slows down wrong passwords. After FREE of them for one name at one address, the next try is only looked at
    after a pause that doubles each time, up to MAX_WAIT seconds. A right password clears that count.

    A whole office shares one address, so one person's mistakes must not stop the others. The address alone has
    its own higher limit, against somebody who tries many names. A right password does not clear that one.

    The longest pause is short, so nobody can lock the desk out for minutes. It still allows only one guess in 30
    seconds, which is hopeless against a long password."""

    FREE, FREE_ADDRESS, WINDOW, MAX_WAIT, KEEP = 5, 20, timedelta(minutes=15), 30, 10_000

    def __init__(self) -> None:
        self.lock = threading.Lock()  # held by the caller while it checks, so parallel guesses cannot slip by
        self._failed: dict[tuple[str, str], list[datetime]] = {}

    def wait(self, address: str, name: str, now: datetime) -> int:
        return max(
            self._wait(self._key(address, name), self.FREE, now),
            self._wait((address, ""), self.FREE_ADDRESS, now),
        )

    def _wait(self, key: tuple[str, str], free: int, now: datetime) -> int:
        recent = self._recent(key, now)
        if len(recent) < free:
            return 0
        pause = min(self.MAX_WAIT, 2 ** (len(recent) - free + 1))
        left = (recent[-1] + timedelta(seconds=pause) - now).total_seconds()
        return max(0, int(left + 0.999))

    def failed(self, address: str, name: str, now: datetime) -> None:
        if len(self._failed) >= self.KEEP:
            self._failed = {k: v for k, v in self._failed.items() if now - v[-1] < self.WINDOW}
        own = self._key(address, name)
        # Beyond FREE the name has its own pause, so one stubborn person does not use up the whole office's tries
        keys = (own, (address, "")) if len(self._recent(own, now)) < self.FREE else (own,)
        for key in keys:
            self._failed[key] = [*self._recent(key, now), now][-40:]  # enough to reach the longest pause

    def passed(self, address: str, name: str) -> None:
        self._failed.pop(self._key(address, name), None)

    def _key(self, address: str, name: str) -> tuple[str, str]:
        return address, name.casefold()  # never "", because a login needs a name

    def _recent(self, key: tuple[str, str], now: datetime) -> list[datetime]:
        return [t for t in self._failed.get(key, []) if now - t < self.WINDOW]


def client_of(request: Request) -> str:
    """Who is trying. Behind a hosting proxy every request comes from the proxy, so the last forwarded address
    is used, but only when the direct caller is a private address. A public caller cannot fake it. The web server
    must be started with --no-proxy-headers, or it puts the first forwarded address here, which the caller writes."""
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for")
    try:
        private = ipaddress.ip_address(peer).is_private
    except ValueError:
        private = False
    return forwarded.split(",")[-1].strip() if forwarded and private else peer


def is_local(request: Request) -> bool:
    """Is this somebody's own computer? Only there the cookie may travel without https. The name alone does not
    count, because the caller writes it: the connection must come from this computer too."""
    host = request.url.hostname or ""
    try:
        near = ipaddress.ip_address(request.client.host if request.client else "").is_loopback
    except ValueError:
        near = True  # no address at all: a test
    return near and (host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost"))


def _signature(ctx: Context, body: str, role: str) -> str:
    # The password is mixed in, so changing it logs everyone with that role out.
    password = ctx.settings.manager_password if role == "manager" else ctx.settings.ops_password
    return ctx.box.digest("ops-session", f"{body}.{ctx.box.digest('ops-password', password)}")


def sign(ctx: Context, session: Session) -> str:
    data = {
        "m": session.email,
        "r": session.role,
        "e": (ctx.clock.now() + LIFETIME).timestamp(),
        "i": secrets.token_urlsafe(9),  # so that logging out ends this login and no other
    }
    body = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return f"{body}.{_signature(ctx, body, session.role)}"


def _note(cookie: str) -> str:
    return "logged_out:" + hashlib.sha256(cookie.encode("utf-8", "replace")).hexdigest()[:32]


def end(ctx: Context, cookie: str) -> None:
    """Logs this login out for good, so that a copy of the cookie is worth nothing. Kept as long as it could live."""
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM note WHERE starts_with(name, 'logged_out:') AND at < %s", (now - LIFETIME,))
        notes.save(conn, _note(cookie), "", now)


def ended(ctx: Context, cookie: str) -> bool:
    with ctx.db.tx() as conn:
        return notes.read(conn, _note(cookie)) is not None


def read(ctx: Context, cookie: str | None) -> Session | None:
    body, _, signature = (cookie or "").partition(".")
    try:
        data = json.loads(base64.urlsafe_b64decode(body.encode() + b"=="))
        email, role, expires = clean_email(str(data["m"])), str(data["r"]), float(data["e"])
    except binascii.Error, ValueError, KeyError, TypeError:
        return None
    if email is None or role not in ("operator", "manager") or not ctx.box.same(signature, _signature(ctx, body, role)):
        return None
    return Session(email, role) if ctx.clock.now().timestamp() < expires else None


def same_origin(request: Request) -> bool:
    """A second guard beside SameSite=Strict, which treats another port on the same machine as the same site.
    Browsers say where a request came from in Sec-Fetch-Site. Origin cannot be relied on here: the app sends
    `Referrer-Policy: no-referrer`, so our own pages post with `Origin: null`."""
    site = request.headers.get("sec-fetch-site")
    if site:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    return origin in (None, "null") or urlsplit(origin).netloc == request.headers.get("host")


def current(ctx: Context, request: Request) -> Session | None:
    """Who is asking. None without a login, after logging out, and from the moment an admin blocks the address."""
    cookie = request.cookies.get(COOKIE)
    session = read(ctx, cookie)
    if session is None or ended(ctx, cookie):
        return None
    with ctx.db.tx() as conn:
        row = conn.execute("SELECT blocked FROM desk_person WHERE email = %s", (session.email,)).fetchone()
    return None if row and row["blocked"] else session


def guards(ctx: Context) -> tuple[Callable[..., Session], Callable[..., Session]]:
    """The two dependencies for routes: logged in, and logged in as a manager."""

    def logged_in(request: Request) -> Session:
        session = current(ctx, request)
        if session is None:
            raise HTTPException(401, "Log in first.")
        if request.method != "GET" and not same_origin(request):
            raise HTTPException(403, "This request came from another site.")
        return session

    def manager(session: Annotated[Session, Depends(logged_in)]) -> Session:
        if not session.manager:
            raise HTTPException(403, "Only a manager can do this. Log in with the manager password.")
        return session

    return logged_in, manager
