"""An operator's messages, bookings and "the bot got this wrong"."""

import re
import time
from datetime import datetime
from uuid import UUID

from fastapi import HTTPException

from console import queries, words
from console.auth import Session
from console.takeover import locked_chat, must_run
from core import conversations, dates, events, messages, proposals
from core.context import Context
from core.types import CourierDown, NotFound

MESSAGE_MAX = 2000
NO_SLOT = {
    "bad_slot": "Pick a slot.",
    "past": "That date has passed.",
    "too_late": "That date is too far ahead.",
    "sunday": "There is no delivery on Sunday.",
    "slot_started": "That slot has already started.",
}
ADDRESS_NO = words.ADDRESS_NO
# Words that may promise money. Not a refusal: "We cannot give a discount" is a good answer, with a second click.
PROMISE = re.compile(
    r"\d\s*(%|per ?cent)|\d\s*(rs\.?|rupees|/-)?\s*off\b|\bdiscounts?\b|\bcoupons?\b|\brefund|\bcash ?back\b"
    r"|(?<!feel )\bfree\b|\bmuft\b|\bchh?oot\b|\bilavasam|\bthallupadi"
    r"|डिस्काउंट|छूट|रिफंड|रिफ़ंड|फ्री|फ़्री|मुफ्त|मुफ़्त|தள்ளுபடி|இலவச|டிஸ்கவுண்ட்|ரீஃபண்ட்|ரீபண்ட்|ஃப்ரீ",
    re.IGNORECASE,
)
ARE_YOU_SURE = "Are you sure? Nobody may promise discounts, refunds or free delivery."
REFUSED = {
    **NO_SLOT,
    **ADDRESS_NO,
    "cancelled": "the chat changed hands or the customer opted out",
    "taken_over": "the chat changed hands",
    "not_current": "a newer action replaced this one",
    "bad_payload": "something is missing from the form",
    "no_landmark": "the address needs a landmark",
    "already_booked": "a re-attempt is already booked",
    "returned": "this shipment is already going back to the seller",
    "ndr_closed": "this failed delivery is already closed",
    "already_prepaid": "this shipment is already paid online",
    "OPTED_OUT": "the courier system says this customer opted out, so it takes no change for this parcel",
    "write_open": "another change on this shipment is still being confirmed",
}


def send(
    ctx: Context, session: Session, conversation_id: UUID, text: str, epoch: int, sure: bool = False
) -> dict:
    text = text.strip()
    if not text:
        raise HTTPException(422, "Write a message first.")
    if len(text) > MESSAGE_MAX:
        raise HTTPException(422, f"Keep it under {MESSAGE_MAX} characters.")
    if PROMISE.search(text) and not sure:
        return {"ok": False, "ask": ARE_YOU_SURE}
    with ctx.db.tx() as conn:
        locked_chat(conn, conversation_id)
        sent = messages.send(
            conn,
            conversation_id,
            text,
            ctx.clock.now(),
            sender=session.actor,
            expected_epoch=epoch,
        )
        if sent is None:
            conv = conversations.get(conn, conversation_id)
            why = queries.why_locked(conn, conv, session) or "This chat changed while you were typing."
            raise HTTPException(409, f"Not sent. {why}")
    return {"ok": True, "seq": sent.seq}


def _payload(ctx: Context, op: str, given: dict) -> dict:
    """The exact payload to save, or a plain reason why not."""
    # Only texts: a list or a number is no address, and 20261224 is no date from the form
    text = lambda key: " ".join(given[key].replace("\0", "").split()) if isinstance(given.get(key), str) else ""
    if op == "reattempt":
        try:
            day = datetime.strptime(text("date"), "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(422, "Pick a date and slot.") from None
        problem = dates.check(day, text("slot"), ctx.clock.now(), ctx.settings.slot_starts)
        if problem:
            raise HTTPException(422, NO_SLOT[problem])
        return {"date": day.isoformat(), "slot": text("slot")}
    if op == "address":
        out = {k: text(k) for k in ("line1", "landmark", "pincode")}
        if not 3 <= len(out["line1"]) <= 200:
            raise HTTPException(422, "Give the house number and street.")
        if not 2 <= len(out["landmark"]) <= 100:
            raise HTTPException(422, "Give a landmark. The courier accepts none, but riders need one.")
        if not re.fullmatch(r"[1-9][0-9]{5}", out["pincode"]):
            raise HTTPException(422, "The pincode must be 6 digits.")
        return out
    if op == "payment_mode":
        return {"mode": "prepaid"}
    reason = text("reason")
    if reason not in ("not_ordered", "customer_refused"):
        raise HTTPException(422, "Pick why it is being returned.")
    return {"reason": reason}


def _check(ctx: Context, conn, conversation_id: UUID, session: Session, epoch: int) -> dict:
    conv = locked_chat(conn, conversation_id)
    must_run(conv, session, epoch)
    locked = queries.why_no_booking(
        conv, session, queries.shipment_writes(conn, conv["tenant_ref"], conv["awb"])
    )
    if locked:
        raise HTTPException(409, locked)
    return conv


def book(
    ctx: Context, session: Session, conversation_id: UUID, op: str, given: dict, agreed: bool, epoch: int
) -> dict:
    """A proposal from the operator, then the same commit the customer's yes uses."""
    if not agreed:
        raise HTTPException(422, "Tick that the customer agreed to exactly this.")
    payload = _payload(ctx, op, given)
    deadline = time.monotonic() + ctx.settings.turn_deadline_s
    with ctx.db.tx() as conn:
        conv = _check(ctx, conn, conversation_id, session, epoch)
    if op == "address":  # no database transaction is open during a courier call
        try:
            pin = ctx.courier.check_pincode(conv["tenant_ref"], payload["pincode"], deadline, conversation_id)
        except CourierDown, NotFound:
            raise HTTPException(
                503, "Could not check the pincode with the courier. Nothing was sent."
            ) from None
        if not (pin.valid and pin.serviceable):
            raise HTTPException(422, "The courier does not deliver to that pincode. Nothing was sent.")
    with ctx.db.tx() as conn:
        conv = _check(ctx, conn, conversation_id, session, epoch)
        brand = conversations.ndr_of(conn, conversation_id)["brand"]
        against = {} if op in ctx.brands.get(brand).allowed_actions else {"brand_rule": "does not allow this"}
        try:
            proposal = proposals.create(conn, conversation_id, op, payload, "operator", ctx.clock.now())
        except proposals.WriteInProgress:
            raise HTTPException(409, "A write is still being confirmed. Do not book again.") from None
        events.record(
            conn, "operator_action", ctx.clock.now(), conversation_id, actor=session.actor,
            action="book", op=op, **against,
        )  # fmt: skip
    result = ctx.courier.commit(proposal["id"], f"operator:{session.name}", epoch, deadline)
    if result.state == "refused":  # nothing was sent, so do not leave a read-back lying around
        with ctx.db.tx() as conn:
            current = proposals.current(conn, conversation_id)
            if current and current["id"] == proposal["id"]:
                proposals.void_current(conn, conversation_id)
    with ctx.db.tx() as conn:  # words for the customer. The operator sends them
        tell = queries.untold(ctx, conn, conversations.get(conn, conversation_id)) if result.state == "succeeded" else None
    return {
        "state": result.state,
        "message": _result_words(result),
        "payment_link": result.payment_link,
        "tell": tell and tell["text"],
    }


def recheck(ctx: Context, session: Session, conversation_id: UUID, epoch: int) -> dict:
    """Looks up a change the courier never confirmed. Sends nothing: it reads the shipment, then either saves the
    change as done or drops it, so the operator can book again."""
    with ctx.db.tx() as conn:
        conv = locked_chat(conn, conversation_id)
        must_run(conv, session, epoch)
        write = queries.stuck_write(queries.shipment_writes(conn, conv["tenant_ref"], conv["awb"]))
    if write is None:
        raise HTTPException(409, "No change is waiting to be checked.")
    result = ctx.courier.recheck(write["id"], session.actor, time.monotonic() + ctx.settings.turn_deadline_s)
    if result.state == "succeeded":
        return {"state": "succeeded", "message": "The courier system shows this change. It is saved as done."}
    if result.state == "rejected":
        text = "The courier system does not show this change, so it is dropped. You can book again."
        return {"state": "refused", "message": text}
    text = {
        "too_soon": "It was sent less than 2 minutes ago and may still arrive. Try again shortly.",
        "no_read": "The courier system is not answering. Try again in a few minutes.",
    }.get(result.code, "Somebody else is checking this change.")
    return {"state": "unknown", "message": text}


def _result_words(result) -> str:
    """Only `succeeded` may read like success."""
    if result.state == "succeeded":
        return "Done. The courier system confirmed it."
    if result.state == "rejected":
        if result.code == "OPTED_OUT":
            return "The courier system says this customer opted out, so it takes no change for this parcel."
        why = words.REFUSAL.get(result.code)
        said = f"said no: {why}" if why else f"said no ({result.code})"
        return f"The courier system {said}. Nothing changed."
    if result.state == "refused":
        why = REFUSED.get(result.code)
        if why:  # the slot reasons are whole sentences on the form, so make them the end of this one
            why = why[0].lower() + why[1:].rstrip(".")
        return f"Not sent: {why or result.code}."
    if result.code == "mismatch":
        return "Not confirmed: the courier answered with different values. Check the shipment before anything else."
    return "Sent, but not confirmed yet. Do not book again."


def flag(ctx: Context, session: Session, conversation_id: UUID, seq: int | None, wrong: bool = True) -> dict:
    """ "The bot got this wrong." Puts the chat's message on the list to check, once. `wrong` false takes it back:
    the mark stays on the timeline, and says who took it back."""
    with ctx.db.tx() as conn:
        locked_chat(conn, conversation_id)
        if (
            seq is not None
            and not conn.execute(
                "SELECT 1 FROM message WHERE conversation_id = %s AND seq = %s", (conversation_id, seq)
            ).fetchone()
        ):
            raise HTTPException(404, "No such message.")
        marks = """conversation_id = %s AND kind = 'flagged' AND (detail->>'seq')::int IS NOT DISTINCT FROM %s
                   AND NOT detail ? 'undone'"""
        if not wrong:
            conn.execute(
                f"UPDATE event SET detail = detail || jsonb_build_object('undone', %s::text) WHERE {marks}",
                (session.name, conversation_id, seq),
            )
        elif not conn.execute(f"SELECT 1 FROM event WHERE {marks}", (conversation_id, seq)).fetchone():
            events.record(conn, "flagged", ctx.clock.now(), conversation_id, actor=session.actor, seq=seq)
    return {"ok": True}
