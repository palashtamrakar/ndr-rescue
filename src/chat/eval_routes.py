"""The two test hooks, only when EVAL_ENABLED is true: docs/system-design.md, section 12. A tester gives a shipment
number and their own TMS key, then plays the customer. The same code answers as in the web chat."""

import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from chat import reminders
from core import conversations
from core.secrets import ensure_tenant, forget_keys
from core.types import CourierDown, Ndr, NotFound, TurnResult, WholeText

HOOK_PLACES = (
    40  # requests at the same time. Each may wait a minute for the courier system, and all share the threads
)


class Start(BaseModel):
    awb: str = Field(max_length=64)
    tms_api_key: str = Field(max_length=512)


class Say(BaseModel):
    text: WholeText


class Keys:
    """Testers' TMS keys. The courier part reads a key from the database, so it is saved before it is tried. If no
    chat came of it, it is removed again, but not while another start still uses it."""

    def __init__(self, ctx):
        self.ctx = ctx
        self._used: Counter[str] = Counter()
        self._guard = threading.Lock()

    @contextmanager
    def lend(self, key: str) -> Iterator[str]:
        with self._guard, self.ctx.db.tx() as conn:
            tenant = ensure_tenant(conn, self.ctx.box, key, "eval")  # saved encrypted. Never logged
            self._used[tenant] += 1
        try:
            yield tenant
        finally:
            with self._guard, self.ctx.db.tx() as conn:
                self._used[tenant] -= 1
                if not self._used[tenant]:
                    del self._used[tenant]
                    forget_keys(conn, tenant)


def build(ctx) -> APIRouter:
    router, keys, places = APIRouter(), Keys(ctx), threading.BoundedSemaphore(HOOK_PLACES)

    @contextmanager
    def place(always=lambda: False) -> Iterator[None]:
        """One of the places for testers, so that they never keep customers and the desk waiting."""
        free = places.acquire(blocking=False)
        if not free and not always():
            raise HTTPException(503, "busy, please try again", {"Retry-After": "5"})
        try:
            yield
        finally:
            if free:
                places.release()

    @router.post("/api/eval/conversations")
    def start(body: Start) -> dict:
        awb, key = body.awb.strip(), body.tms_api_key.strip()
        if not key or not key.isascii() or not key.isprintable():
            raise HTTPException(401, "the TMS key was refused")
        if not awb or not awb.isascii() or not awb.isprintable():
            raise HTTPException(404, "no such shipment")
        deadline = time.monotonic() + ctx.settings.hook_deadline_s
        with place():
            with keys.lend(key) as tenant:
                ndr, ship = _read(ctx, tenant, awb, deadline)
                cid = _open_chat(ctx, tenant, awb, ndr, ship)
            ctx.chat.start(cid)
        return {"conversation_id": str(cid), "messages": _texts(ctx, cid, None)}

    @router.post("/api/eval/conversations/{conversation_id}/messages")
    def message(conversation_id: str, body: Say) -> dict:
        deadline = time.monotonic() + ctx.settings.hook_deadline_s
        cid = _find(ctx, conversation_id)
        with place(always=lambda: ctx.chat.says_stop(cid, body.text)):
            result = ctx.chat.handle_customer_message(cid, body.text, deadline=deadline)
        return {"messages": _texts(ctx, cid, result)}

    return router


def _read(ctx, tenant: str, awb: str, deadline: float):
    try:
        return ctx.courier.get_ndr(tenant, awb, deadline), ctx.courier.get_shipment(tenant, awb, deadline)
    except NotFound as e:
        if e.args[:1] != ("key",):
            raise HTTPException(404, "no such shipment") from None
        raise HTTPException(401, "the TMS key was refused") from None
    except CourierDown:
        raise HTTPException(503, "the TMS is not answering, please try again") from None


def _open_chat(ctx, tenant: str, awb: str, ndr: Ndr | None, ship) -> UUID:
    """The same chat again if the customer has not spoken in it yet, otherwise a new one."""
    now = ctx.clock.now()
    with ctx.db.tx() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{tenant}:{awb}",))
        last = conn.execute(
            """SELECT id, last_customer_message_at FROM conversation WHERE tenant_ref = %s AND awb = %s
               AND mode = 'eval' ORDER BY created_at DESC, id LIMIT 1""",
            (tenant, awb),
        ).fetchone()
        if last and last["last_customer_message_at"] is None:
            return last["id"]
        nothing_open = ndr is None or ndr.status != "open" or ship.status != "NDR"
        ndr = ndr or Ndr(ndr_id=f"none-{awb}", awb=awb, reason_code="", attempted_at=now, status="closed")
        cid, _ = conversations.create_for_ndr(
            conn, ctx.box, ndr, tenant, "eval", "eval", now, ctx.settings.opt_out_scope, contact=False
        )
        reminders.save_shipment(conn, cid, ship, now)
        if nothing_open:
            conversations.update(conn, cid, draft={"closed": True})
    return cid


def _find(ctx, conversation_id: str) -> UUID:
    try:
        cid = UUID(conversation_id)
    except ValueError:
        raise HTTPException(404, "no such conversation") from None
    with ctx.db.tx() as conn:
        conv = conversations.get(conn, cid)
    if conv is None or conv["mode"] != "eval":  # these routes never touch a real customer's chat
        raise HTTPException(404, "no such conversation")
    return cid


def _texts(ctx, cid: UUID, result: TurnResult | None) -> list[dict]:
    """This turn's messages, and any that were saved between two calls. After a STOP only this turn's, which is
    the one confirmation. `result` is None at the start: then everything said so far."""
    with ctx.db.tx() as conn:
        rows = conn.execute(
            """UPDATE message SET returned_at = coalesce(returned_at, %s) WHERE conversation_id = %s
                 AND sender <> 'customer' AND (returned_at IS NULL OR %s) RETURNING seq, body""",
            (ctx.clock.now(), cid, result is None),
        ).fetchall()
        stopped = conversations.get(conn, cid)["suppressed"]
    found = {} if stopped else {r["seq"]: r["body"] for r in rows}
    found |= {m.seq: m.text for m in result.messages} if result else {}
    return [{"text": found[seq]} for seq in sorted(found)]
