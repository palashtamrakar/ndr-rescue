"""The handoff card: why the chat is here, what is done, what is not, and the next step.

Built from saved states and codes only. No model writes it, so it cannot invent anything.
"""

from datetime import date

from console import words
from core import dates

UNSETTLED = ("prepared", "sending", "unknown")

WHY = {
    "stop_check": "The last message may mean STOP. The bot is silent until a person looks.",
    "write_unknown": "A change was sent to the courier system and its result is not known.",
    "write_rejected": "The courier system refused a change.",
    "fixed_no_slot": "The address or payment was fixed, but no delivery slot is booked.",
    "asked_human": "The customer asked for a person.",
    "change_after_booking": "The customer wants to change something already recorded.",
    "action_not_allowed": "The customer asked for something this brand does not let the bot do.",
    "unclear": "The bot could not understand the customer twice in a row.",
    "no_reply": "No reply, even after the reminder.",
    "bot_failed": "Something went wrong in the app, so the bot did not do its part in this chat.",
    "not_found": "The courier system does not know this shipment, so the bot did not write to the customer.",
}
NEXT = {
    "stop_check": "Read the last message. If they meant stop, choose Opt out. If not, take over.",
    "write_unknown": "Take over, open Book and choose Check with the courier. Do not book again before that.",
    "write_rejected": "Ask the customer for a correction, then book again.",
    "fixed_no_slot": "Offer two slots, then book the one they pick.",
    "asked_human": "Take over and reply.",
    "change_after_booking": "Say what is recorded now. Do not promise a change the courier cannot make.",
    "action_not_allowed": "Decide with the brand, then take over and reply.",
    "unclear": "Take over, ask what they want, then book it.",
    "no_reply": "Call them on the desk phone, or take over and close the chat.",
    "bot_failed": "Read the chat, then take over and carry on from there.",
    "not_found": "Check the shipment number with the courier. Then take over and write, or close the chat.",
}
TAKEN = {  # the same steps once a person has the chat, so the card never says "Take over" to the one who did
    "stop_check": "Read the last message. If they meant stop, choose Opt out. If not, reply.",
    "write_unknown": "Open Book and choose Check with the courier. Do not book again before that.",
    "asked_human": "Reply, then book what they want.",
    "action_not_allowed": "Decide with the brand, then reply.",
    "unclear": "Ask what they want, then book it.",
    "no_reply": "Call them on the desk phone, or close the chat.",
    "bot_failed": "Read the chat, then carry on from there.",
    "not_found": "Check the shipment number with the courier. Then write to the customer, or close the chat.",
}


def _done(write: dict) -> str:
    when = words.clock_time(write["settled_at"] or write["created_at"])
    body, op = write["body"], write["op"]
    if op == "reattempt":
        what = f"Re-attempt booked for {dates.label_en(date.fromisoformat(body['date']), body['slot'])}"
    else:
        what = {
            "address": "New address saved",
            "payment_mode": "Switched to prepaid, payment link made",
            "rto": "Return recorded",
            "opt_out": "Opt-out recorded",
        }[op]
    return f"{what}. Confirmed by the courier system, {when}."


def card(conv: dict, writes: list[dict], read_back: dict | None, override_by: str | None) -> dict:
    """`writes` are this chat's writes, oldest first. `override_by` is who kept chatting after a STOP."""
    owner, reason = conv["owner"], conv["desk_reason"]
    open_write = any(w["state"] in UNSETTLED for w in writes)
    stuck_write = any(w["state"] == "needs_human" for w in writes)

    if conv["suppressed"]:
        why, step = "The customer opted out.", "Do not contact this customer."
    elif conv["stop_requested_at"]:
        why = f"The customer asked to stop while {words.person(owner)} runs the chat."
        step = "Answer the pop-up: opt out, or override only if this was not a real STOP."
    elif reason:
        why, step = WHY[reason], NEXT[reason] if owner == "bot" else TAKEN.get(reason, NEXT[reason])
    elif owner != "bot":
        why = f"{words.person(owner)} took this chat over."
        step = "Reply or book, then hand it back or close it."
    elif conv["phase"] in ("BOOKED", "RETURNING", "CLOSED_POLITELY"):
        why = f"Not with the desk. {words.PHASE[conv['phase']]}."
        step = "Nothing to do."
    else:
        why = "Not with the desk. The bot is handling it."
        step = "Nothing to do unless you want to jump in."
    if override_by and not conv["suppressed"]:
        why = f"{words.person(override_by)} kept chatting after a STOP. {why}"
        step = f"{step} The bot will never message them again: handing back or closing opts them out."
    if open_write and not conv["suppressed"]:
        step = "Wait for the courier's answer. Do not book again."

    done = []
    if conv["first_contact_at"]:
        done.append(f"First message sent {words.clock_time(conv['first_contact_at'])}.")
    if conv["reminder_sent_at"]:
        done.append(f"Reminder sent {words.clock_time(conv['reminder_sent_at'])}.")
    done += [_done(w) for w in writes if w["state"] == "succeeded"]

    not_done = []
    for w in writes:
        name = words.OP[w["op"]]
        if w["state"] in UNSETTLED:
            not_done.append(f"{name} sent, not confirmed yet.")
        elif w["state"] == "needs_human":
            not_done.append(f"{name} is not confirmed. A person must check it with the courier.")
        elif w["state"] == "rejected":
            not_done.append(f"{name} refused by the courier system ({w['error_code']}).")
    if read_back:
        not_done.append(f"{words.OP[read_back['op']]} read back to the customer, no yes yet.")
    if conv["suppressed"]:
        if not any(w["op"] == "opt_out" and w["state"] == "succeeded" for w in writes):
            not_done.append("The courier system has not confirmed the opt-out yet.")
    elif conv["outcome"] is None:
        not_done.append("No re-attempt booked and no return recorded.")

    warnings = []
    if open_write:
        warnings.append("A write is still being confirmed. Do not book again.")
    if stuck_write:
        warnings.append("A change was never confirmed. Check it with the courier before booking.")
    return {"why": why, "done": done, "not_done": not_done, "next": step, "warnings": warnings}
