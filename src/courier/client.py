"""Calls to the TMS. `once` makes one call. `read` repeats a read until it works or time is up.

This is the only layer that retries reads, and writes.py is the only one that retries writes. Nothing below
them may retry, or one outage would multiply our calls.
"""

import json
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import httpx

from core.secrets import tenant_key
from core.types import CourierDown, NotFound, Shipment
from courier import wire
from courier.limiter import Limiter
from courier.network import Transport, ends_at

log = logging.getLogger("courier")
CALL_S = 3.0  # one call may take this long, from start to finish
MIN_READ_S = 0.3  # not worth starting a read with less time than this
READ_TRIES = 4
DEFAULT_WAIT_S = 5.0  # after a 429 that does not say how long
LONGEST_WAIT_S = 120.0  # after one that asks for more. A STOP must not wait for hours
MAX_BYTES = 5_000_000
KEY_REFUSED = ("UNAUTHORIZED", "HTTP_401", "HTTP_403")


@dataclass(frozen=True, slots=True)
class Reply:
    """ok: 2xx with readable JSON. refused: a 4xx, final. limited: 429, nothing was done.
    unsure: no answer, a 5xx or something unreadable. A write may or may not have happened."""

    kind: Literal["ok", "refused", "limited", "unsure"]
    code: str | None = None  # the TMS's code, or timeout, no_connection, http_500, unreadable
    data: Any = None
    wait: float = 0.0  # seconds, for limited


class Client:
    def __init__(self, ctx, limiter: Limiter, transport: httpx.BaseTransport | None = None):
        self.ctx, self.limiter = ctx, limiter
        self.http = httpx.Client(
            base_url=ctx.settings.tms_base_url,
            transport=transport or Transport(),
            follow_redirects=False,
            headers={"Accept": "application/json", "User-Agent": "ndr-app"},
        )
        logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs addresses, with the AWB or pincode
        self._keys: dict[str, str] = {}
        self._works: set[str] = set()  # keys that the TMS accepted at their last call from here

    def _key(self, tenant_ref: str) -> str:
        if tenant_ref not in self._keys:
            with self.ctx.db.tx() as conn:
                self._keys[tenant_ref] = tenant_key(conn, self.ctx.box, tenant_ref)
        return self._keys[tenant_ref]

    def once(
        self,
        tenant_ref: str,
        method: str,
        path: str,
        params: dict | None = None,
        body: dict | None = None,
        idem_key: str | None = None,
        timeout: float | None = None,
    ) -> Reply:
        """One call. Never raises. The caller has already taken a place from the limiter."""
        key = self._key(tenant_ref)
        if not (key.isascii() and key.isprintable()):  # a tester typed something that cannot be a key
            return Reply("refused", "UNAUTHORIZED")
        headers = {"Authorization": f"Bearer {key}"}
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        timeout = timeout or CALL_S
        ends = time.monotonic() + timeout
        try:
            with ends_at(ends), self.http.stream(
                method,
                path,
                params=params,
                json=body,
                headers=headers,
                timeout=httpx.Timeout(timeout, connect=min(timeout, 2.0)),
            ) as r:
                raw = b""
                for chunk in r.iter_bytes():
                    raw += chunk
                    if time.monotonic() > ends or len(raw) > MAX_BYTES:
                        return Reply("unsure", "timeout")
                reply = self._judge(r, raw)
        except httpx.TimeoutException:
            return Reply("unsure", "timeout")
        except httpx.HTTPError, httpx.StreamError, OSError:
            return Reply("unsure", "no_connection")
        self._note_key(tenant_ref, reply)
        return reply

    def _note_key(self, tenant_ref: str, reply: Reply) -> None:
        """Saves since when the TMS refuses this key, for the console. Written only when it changes."""
        if reply.code in KEY_REFUSED:
            self._works.discard(tenant_ref)
            with self.ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE tenant SET refused_at = %s WHERE ref = %s AND refused_at IS NULL",
                    (self.ctx.clock.now(), tenant_ref),
                )
        elif reply.kind == "ok" and tenant_ref not in self._works:
            with self.ctx.db.tx() as conn:
                conn.execute(
                    "UPDATE tenant SET refused_at = NULL WHERE ref = %s AND refused_at IS NOT NULL", (tenant_ref,)
                )
            self._works.add(tenant_ref)

    def _judge(self, r: httpx.Response, raw: bytes) -> Reply:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if 200 <= r.status_code < 300:
            return Reply("ok", data=data) if isinstance(data, dict) else Reply("unsure", "unreadable")
        if r.status_code == 429:
            return Reply("limited", "RATE_LIMITED", wait=self._retry_after(r.headers.get("Retry-After")))
        if 400 <= r.status_code < 500 and r.status_code != 408:
            return Reply("refused", wire.error_code(r.status_code, data))
        return Reply("unsure", f"http_{r.status_code}")

    def _retry_after(self, value: str | None) -> float:
        """Seconds or an HTTP date, and never more than LONGEST_WAIT_S."""
        try:
            wait = float(value or "")
        except ValueError:
            try:
                at = parsedate_to_datetime(value or "")
                at = at if at.tzinfo else at.replace(tzinfo=UTC)
                wait = (at - self.ctx.clock.now()).total_seconds()
            except TypeError, ValueError, OverflowError:
                return DEFAULT_WAIT_S
        return DEFAULT_WAIT_S if wait != wait else min(LONGEST_WAIT_S, max(0.0, wait))  # `!=`: "nan" is no number

    def read[T](
        self,
        tenant_ref: str,
        path: str,
        params: dict | None,
        parse: Callable[[dict], T],
        deadline: float,
        priority: int,
    ) -> T:
        """Raises NotFound for a 404 or a refused key, and CourierDown (or Limited) when time is up."""
        for n in range(READ_TRIES):
            if deadline - time.monotonic() < MIN_READ_S:
                raise CourierDown("no_time")
            self.limiter.take(tenant_ref, priority, deadline - MIN_READ_S)
            left = max(MIN_READ_S, deadline - time.monotonic())
            reply = self.once(tenant_ref, "GET", path, params, timeout=min(CALL_S, left))
            if reply.kind == "ok":
                try:
                    return parse(reply.data)
                except KeyError, TypeError, ValueError, AttributeError, OverflowError:
                    reply = Reply("unsure", "unreadable")
            if reply.kind == "refused":
                if reply.code in KEY_REFUSED:
                    raise NotFound("key")
                if reply.code in ("NOT_FOUND", "HTTP_404"):
                    raise NotFound("awb")
                raise CourierDown(reply.code)
            if reply.kind == "limited":
                self.limiter.hold(tenant_ref, reply.wait)  # the next take() waits, if there is time
                continue
            pause = random.uniform(0.5, 1) * 0.4 * 2**n
            if n + 1 == READ_TRIES or pause + MIN_READ_S > deadline - time.monotonic():
                raise CourierDown(reply.code)
            self.ctx.clock.sleep(pause)
        raise CourierDown("rate_limit")

    def shipment(self, tenant_ref: str, awb: str, deadline: float, priority: int = 1) -> Shipment:
        if not wire.SAFE_ID.fullmatch(awb):
            raise NotFound("awb")

        def parse(d: dict) -> Shipment:
            s = wire.read_shipment(d, self.ctx.clock.now())
            if s.awb != awb:
                raise ValueError("another shipment")
            return s

        return self.read(tenant_ref, wire.shipment(awb), None, parse, deadline, priority)
