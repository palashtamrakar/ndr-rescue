"""Saved codes in plain words. The pages and the handoff card use the same ones."""

import re

from core.clock import IST

PHASE = {
    "NEW": "Not contacted yet",
    "AWAITING_CUSTOMER": "Waiting for customer",
    "COLLECTING": "Collecting details",
    "AWAITING_CONFIRMATION": "Waiting for a yes",
    "WRITING": "Being confirmed",
    "SLOT_OFFERED": "Slot offered",
    "BOOKED": "Booked",
    "RETURNING": "Return recorded",
    "CLOSED_POLITELY": "Closed politely",
    "NEEDS_DESK": "Needs desk",
    "OPTED_OUT": "Opted out",
}
DESK = {
    "stop_check": "Maybe STOP",
    "write_unknown": "Write unknown",
    "write_rejected": "Write refused",
    "fixed_no_slot": "Fixed, no slot",
    "asked_human": "Asked for a person",
    "change_after_booking": "Change after booking",
    "action_not_allowed": "Brand does not allow it",
    "unclear": "Unclear",
    "no_reply": "No reply",
}
REASON = {
    "CUSTOMER_NOT_REACHABLE": "Not reachable",
    "ADDRESS_ISSUE": "Address issue",
    "FUTURE_DELIVERY_REQUESTED": "Later delivery asked",
    "COD_NOT_READY": "Cash not ready",
    "CUSTOMER_REFUSED": "Refused at the door",
}
LANGUAGE = {"en": "English", "hi": "Hindi", "hinglish": "Hinglish", "ta": "Tamil", "tanglish": "Tanglish"}
OP = {
    "reattempt": "Re-attempt",
    "address": "Address change",
    "payment_mode": "Payment link",
    "rto": "Return",
    "opt_out": "Opt-out",
}
# 10 digits, maybe split 5 and 5, maybe with +91 or 0 in front. Pincodes (6 digits) are left alone.
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?\d{5}[\s-]?\d{5}(?!\d)")


def person(owner: str) -> str:
    """'human:Fatima' is Fatima, 'bot' is the bot."""
    return "the bot" if owner == "bot" else owner.removeprefix("human:")


def clock_time(at) -> str:
    local = at.astimezone(IST)
    return f"{local.day} {local:%b %H:%M}"


def hide_phones(text: str) -> str:
    """Phones show the last 4 digits only, also when a customer types one in a message."""
    return PHONE.sub(lambda m: "••••" + re.sub(r"\D", "", m.group())[-4:], text)
