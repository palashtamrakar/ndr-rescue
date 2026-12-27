"""Saved codes in plain words. The pages and the handoff card use the same ones."""

from core import private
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
    "NEEDS_DESK": "With the desk",
    "OPTED_OUT": "Opted out",
}
DESK = {
    "stop_check": "May have said STOP",
    "serious": "Serious report",
    "write_unknown": "Change not confirmed",
    "write_rejected": "Courier refused the change",
    "fixed_no_slot": "No delivery time yet",
    "asked_human": "Asked for a person",
    "change_after_booking": "Change after booking",
    "action_not_allowed": "Brand does not allow it",
    "reopened": "Opened again",
    "costly_return": "Return of a costly parcel",
    "call_first": "Wants a call before delivery",
    "unclear": "Unclear",
    "no_reply": "No reply",
    "bot_failed": "The bot failed",
    "not_found": "Parcel not known",
}
ABOUT = {  # what a serious report is about
    "safety": "The customer reported danger or bad behaviour.",
    "fraud": "The customer reported a possible fraud.",
    "legal": "The customer spoke of the police, a court or a consumer case.",
    "damage": "The customer reported a damaged, opened or wrong parcel.",
    "money": "The customer reported a problem with money they paid.",
}
HAPPENED = {  # what the operator says when a case ends
    "helped": "We did what they wanted",
    "could_not": "We could not do what they wanted",
    "no_answer": "The customer did not answer",
    "not_stop": "It was not a STOP",
    "not_needed": "The bot could have done this",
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
    "reattempt": "New delivery time",
    "address": "Address change",
    "payment_mode": "Payment link",
    "rto": "Return",
    "opt_out": "Opt-out",
}


def failure(code: str | None) -> str:
    """Why the delivery failed. The courier may send a reason we do not know."""
    return REASON.get(code or "") or (code or "no reason given").replace("_", " ").capitalize()


ADDRESS_NO = {
    "BAD_PINCODE": "that pincode is not valid",
    "NOT_SERVICEABLE": "the courier does not deliver to that pincode",
}
REFUSAL = ADDRESS_NO | {
    "BAD_DATE": "it does not deliver on that day",
    "BAD_SLOT": "it does not deliver at that time",
    "NOT_FOUND": "it does not know this shipment",
    "OPTED_OUT": "it says this customer opted out",
    "ndr_closed": "this failed delivery is already closed",
}


def refusal(code: str | None) -> str:
    """Why the courier system said no. A code we do not know is shown without its underscores."""
    return REFUSAL.get(code or "") or (code or "no reason given").replace("_", " ").lower()


def ordinal(n: int) -> str:
    """2nd, 3rd, 4th: which delivery attempt it was."""
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def person(owner: str) -> str:
    """'human:Fatima' is Fatima, 'bot' is the bot."""
    return "the bot" if owner == "bot" else owner.removeprefix("human:")


def clock_time(at) -> str:
    local = at.astimezone(IST)
    return f"{local.day} {local:%b %H:%M}"


def hide_phones(text: str) -> str:
    """Phones show the last 4 digits only, also when a customer types one in a message."""
    return private.hide(text)
