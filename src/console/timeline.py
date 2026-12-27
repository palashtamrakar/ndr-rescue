"""One list per shipment, oldest first: our events, our write ledger and the courier system's own entries,
each marked with its source. If the courier system is down, ours still show."""

import time
from uuid import UUID

from fastapi import HTTPException

from console import card, queries, words
from core import conversations
from core.context import Context
from core.types import CourierDown, NotFound

EVENT = {
    "ndr_received": "Failed delivery received",
    "write_prepared": "Change prepared",
    "write_attempt": "Change sent",
    "write_result": "Answer to the change",
    "pincode_checked": "Pincode checked",
    "first_contact": "First contact",
    "read_back": "Read back to the customer",
    "customer_yes": "Customer said yes",
    "language_chosen": "Customer changed the language",
    "reminder_sent": "Reminder sent",
    "opted_out": "Opted out",
    "stop_check": "May have said STOP: waiting for a person",
    "stop_requested": "STOP while a person runs the chat",
    "stop_overridden": "STOP overridden",
    "stop_undone": "Opt-out taken back",
    "customer_message": "Customer message",
    "bot_message": "Bot message",
    "operator_message": "Operator message",
    "handed_to_desk": "Handed to the desk",
    "taken_over": "Taken over",
    "handed_back": "Handed back to the bot",
    "closed": "Case closed",
    "freed": "Free again, for whoever takes it",
    "note_added": "Note written",
    "passed_on": "Passed on",
    "reopened": "Case opened again",
    "phone_seen": "Looked at the full phone number",
    "person_blocked": "Desk address blocked or allowed",
    "person_admin": "Desk admin added or removed",
    "operator_action": "Operator action",
    "flagged": "Marked: the bot got this wrong",
    "labelled": "A reading was checked",
    "chat_opened": "Chat opened",
    "call_started": "The customer called",
    "call_answered": "Call answered",
    "call_ended": "Call ended",
}
COURIER = {
    "DELIVERY_FAILED": "Delivery failed",
    "REATTEMPT_SCHEDULED": "New delivery time booked",
    "ADDRESS_UPDATED": "Address updated",
    "PAYMENT_LINK_SENT": "Payment link sent",
    "RTO_CONFIRMED": "Return confirmed",
    "CUSTOMER_OPTED_OUT": "Customer opted out",
}
OURS = {  # what the courier writes down when one of our own changes went through
    "REATTEMPT_SCHEDULED": "reattempt", "ADDRESS_UPDATED": "address", "PAYMENT_LINK_SENT": "payment_mode",
    "RTO_CONFIRMED": "rto", "CUSTOMER_OPTED_OUT": "opt_out",
}  # fmt: skip
# The history shows only what the chat beside it does not: who had the chat, what was changed, and what the courier did.
# The rest is the proof in a dispute, and stands behind "Show technical details".
TOLD = {
    "opted_out", "stop_requested", "stop_overridden", "stop_undone", "handed_to_desk", "taken_over", "handed_back",
    "closed", "freed", "passed_on", "reopened", "call_started", "call_answered", "call_ended", "language_chosen",
}  # fmt: skip
# Details shown as they are. ADDRESS_UPDATED carries the address, and an unknown code might, so both are hidden.
SHOWN = set(COURIER) - {"ADDRESS_UPDATED"}


def _told(event: dict) -> str | None:
    """One of our own steps as a sentence, or None if only the technical details show it."""
    detail = event["detail"]
    if event["kind"] not in TOLD or detail.get("solved"):
        return None
    title, reason = EVENT[event["kind"]], detail.get("reason")
    if event["kind"] == "handed_to_desk" and reason in words.DESK:
        return f"Came to the desk: {words.DESK[reason]}"
    who = event["actor"] or ""
    return f"{title} by {words.person(who)}" if who.startswith("human:") else title


def timeline(ctx: Context, conversation_id: UUID) -> dict:
    with ctx.db.tx() as conn:
        conv = conversations.get(conn, conversation_id)
        if conv is None:
            raise HTTPException(404, "No such chat.")
        events = conn.execute(
            """SELECT e.* FROM event e LEFT JOIN conversation c ON c.id = e.conversation_id
               WHERE e.awb = %s AND (c.id IS NULL OR c.tenant_ref = %s) ORDER BY e.at, e.id""",
            (conv["awb"], conv["tenant_ref"]),
        ).fetchall()
        writes = queries.shipment_writes(conn, conv["tenant_ref"], conv["awb"])

    # Each entry sorts by time, then ours before the courier's, then the order they were saved in.
    entries = [
        (
            (e["at"], 0, e["id"]),
            {
                "source": "app",
                "kind": e["kind"],
                "title": EVENT.get(e["kind"], e["kind"]),
                "told": _told(e),
                "by": words.person(e["actor"]) if e["actor"] else None,
                "detail": ", ".join(
                    f"{k} {words.OP.get(v, v) if k == 'op' else v}"
                    for k, v in sorted(e["detail"].items())
                    if v is not None
                ),
            },
        )
        for e in events
    ]
    for n, w in enumerate(writes):
        entries.append(
            (
                (w["created_at"], 1, n),
                {
                    "source": "ledger",
                    "kind": w["op"],
                    "title": f"Change: {words.OP[w['op']]}",
                    "told": f"{card.done(w)}, confirmed" if w["state"] == "succeeded" else card.refused(w),
                    "state": w["state"],
                    "tries": w["attempts"],
                    "key": str(w["idem_key"])[-4:],
                    "proof": w["proof"],
                    "code": w["error_code"],
                    "by": w["confirmed_by"],
                },
            )
        )

    problem = None
    try:  # a low priority, so desk screens never starve the bot's own calls
        shipment = ctx.courier.get_shipment(conv["tenant_ref"], conv["awb"], time.monotonic() + 8, priority=2)
    except CourierDown:
        shipment, problem = None, "The courier system is not answering. Only our own records are shown."
    except NotFound:
        shipment, problem = None, "The courier system has no such shipment. Only our own records are shown."
    known = {w["op"] for w in writes if w["state"] == "succeeded"}
    for n, t in enumerate(shipment.timeline if shipment else []):
        detail = words.hide_phones(t.detail) if t.code in SHOWN else ("hidden" if t.detail else "")
        entries.append(
            (
                (t.at, 2, n),
                {
                    "source": "courier", "kind": t.code, "title": COURIER.get(t.code, t.code), "detail": detail,
                    "told": None if OURS.get(t.code) in known else COURIER.get(t.code, words.failure(t.code)),
                },  # fmt: skip
            )
        )

    entries.sort(key=lambda x: x[0])
    return {
        "awb": conv["awb"],
        "courier_problem": problem,
        "entries": [{"at": key[0].isoformat(), **entry} for key, entry in entries],
    }
