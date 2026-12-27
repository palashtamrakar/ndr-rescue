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
    "serious": "Serious report",
    "write_unknown": "Write unknown",
    "write_rejected": "Write refused",
    "fixed_no_slot": "Fixed, no slot",
    "asked_human": "Asked for a person",
    "change_after_booking": "Change after booking",
    "action_not_allowed": "Brand does not allow it",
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
    "reattempt": "Re-attempt",
    "address": "Address change",
    "payment_mode": "Payment link",
    "rto": "Return",
    "opt_out": "Opt-out",
}
_GAP = r"[\s.–-]{0,3}"  # people split a number in any way: 987 654 3210, 98-76-54-32-10, 98765 - 43210
PHONE = re.compile(
    rf"(?<!\d)(?:\+|00)?(?:91{_GAP})?[6-9६-९௬-௯](?:{_GAP}\d){{9}}(?!\d)"  # an Indian mobile starts with 6 to 9
    rf"|(?<!\d)[0०௦]{_GAP}\d(?:{_GAP}\d){{9}}(?!\d)"  # with 0 in front, also a landline
    rf"|\+\d(?:{_GAP}\d){{7,14}}(?!\d)"  # another country
    r"|(?<!\d)\d{5}[\s-]?\d{5}(?!\d)"  # any other 10 digits. Pincodes, dates and prices are left alone
)


def person(owner: str) -> str:
    """'human:Fatima' is Fatima, 'bot' is the bot."""
    return "the bot" if owner == "bot" else owner.removeprefix("human:")


def clock_time(at) -> str:
    local = at.astimezone(IST)
    return f"{local.day} {local:%b %H:%M}"


def hide_phones(text: str) -> str:
    """Phones show the last 4 digits only, also when a customer types one in a message."""
    return PHONE.sub(lambda m: "••••" + re.sub(r"\D", "", m.group())[-4:], text)
