"""The handoff card: why the chat is here, what is done, what is not, and the next step.

Built from saved states and codes only. No model writes it, so it cannot invent anything.
"""

from datetime import date

from console import words
from core import dates

UNSETTLED = ("prepared", "sending", "unknown")
PARCEL_GONE = {  # a new booking would be refused as well
    "ndr_closed": "The courier system refused the change: this failed delivery is already closed.",
    "NOT_FOUND": "The courier system does not know this shipment.",
}
STOPPED = {  # the reader's reason, in words
    "stop_hint": "A weak hint that they want us to stop.",
    "too_long": "The message is too long for the bot.",
    "unreadable": "Written in a language the bot cannot read.",
    "readers_disagree": "The two readers disagree.",
    "readers_lost": "Neither of the two readers understood it.",
    "reader_error": "The reader failed on this message.",
}

WHY = {
    "stop_check": "The last message may mean STOP. The bot is silent until a person looks.",
    "serious": "The customer reported something serious.",
    "write_unknown": "A change was sent to the courier system and its result is not known.",
    "write_rejected": "The courier system refused a change.",
    "fixed_no_slot": "The address or payment was fixed, but no delivery slot is booked.",
    "asked_human": "The customer asked for a person.",
    "change_after_booking": "The customer wants to change something already recorded.",
    "action_not_allowed": "The customer asked for something this brand does not let the bot do.",
    "reopened": "A colleague opened this closed case again. The notes say why.",
    "costly_return": "The customer wants to return a costly parcel, so a person confirms it.",
    "call_first": "The customer wants a call before the delivery.",
    "unclear": "The bot could not understand the customer twice in a row.",
    "no_reply": "The customer did not reply.",
    "bot_failed": "Something went wrong in the app, so the bot did not do its part in this chat.",
    "not_found": "The courier system does not know this shipment, so the bot did not write to the customer.",
}
NEXT = {
    "stop_check": "Read the last message. If they meant stop, choose Opt out. If not, take over.",
    "serious": "Take over now, reply, and tell your manager.",
    "write_unknown": "Take over, then check the change with the courier. Do not book again before that.",
    "write_rejected": "Ask the customer for a correction, then book again.",
    "fixed_no_slot": "Offer two slots, then book the one they pick.",
    "asked_human": "Take over and reply.",
    "change_after_booking": "Say what is recorded now. Do not promise a change the courier cannot make.",
    "action_not_allowed": "Decide with the brand, then take over and reply.",
    "reopened": "Read the notes, then take over.",
    "costly_return": "Take over, ask if they are sure, then record the return or book a new slot.",
    "call_first": "Pass it on to the delivery branch, then take over and close the case. The customer was promised no call.",
    "unclear": "Take over, ask what they want, then book it.",
    "no_reply": "Take over, then press Show number and call them, or close the case.",
    "bot_failed": "Read the chat, then take over and carry on from there.",
    "not_found": "Check the shipment number with the courier. Then take over and write, or close the chat.",
}
TAKEN = {  # the same steps once a person has the chat, so the card never says "Take over" to the one who did
    "stop_check": "Read the last message. If they meant stop, choose Opt out. If not, reply.",
    "serious": "Reply now, and tell your manager.",
    "write_unknown": "Check the change with the courier. Do not book again before that.",
    "asked_human": "Reply, then book what they want.",
    "action_not_allowed": "Decide with the brand, then reply.",
    "reopened": "Read the notes, then do what is still open.",
    "costly_return": "Ask if they are sure, then record the return or book a new slot.",
    "call_first": "Pass it on to the delivery branch, then close the case. The customer was promised no call.",
    "unclear": "Ask what they want, then book it.",
    "no_reply": "Press Show number and call them, or close the case.",
    "bot_failed": "Read the chat, then carry on from there.",
    "not_found": "Check the shipment number with the courier. Then write to the customer, or close the chat.",
}


def done(write: dict) -> str:
    """What a confirmed change did."""
    body, op = write["body"], write["op"]
    if op == "reattempt":
        what = f"Delivery booked for {dates.label_en(date.fromisoformat(body['date']), body['slot'])}"
    else:
        what = {
            "address": "New address saved",
            "payment_mode": "Switched to prepaid, payment link made",
            "rto": "Return recorded",
            "opt_out": "Opt-out recorded",
        }[op]
    return what


def refused(write: dict) -> str:
    """What became of a change that was not confirmed."""
    name, state, code = words.OP[write["op"]], write["state"], write["error_code"]
    if state == "rejected":
        return f"{name} refused by the courier system: {words.refusal(code)}."
    if state == "cancelled":
        return f"{name} was not sent."
    return f"{name} is not confirmed{'' if state == 'needs_human' else ' yet'}."


def _done(write: dict) -> str:
    return f"{done(write)}. Confirmed by the courier system, {words.clock_time(write['settled_at'] or write['created_at'])}."


def guesses(row: dict) -> list[str]:
    """What the two readers thought, if the bot was not sure. For a person to read, never to act on."""
    if row["status"] not in ("unsure", "pause") or row["why"] == "unreadable":
        return []
    signals = row["signals"] or {}
    found = [signals.get("rules_act"), signals.get("clf_act"), *signals.get("maybe", [])]
    return [act for act in dict.fromkeys(found) if act and act != "unclear"]


def heard(row: dict | None) -> dict | None:
    """The customer's words, why the bot stopped at them, and its guesses. `row` is a message with its reading."""
    if row is None:
        return None
    why, signals, acts = None, row["signals"] or {}, guesses(row)
    if row["status"] in ("unsure", "pause"):
        why = STOPPED.get(row["why"], "The bot was not sure what they meant.")
        if row["why"] == "stop_hint" and (signals.get("rules_act") == "opt_out") != (signals.get("clf_act") == "opt_out"):
            why = "Only one of the two readers saw a STOP."
    return {
        "text": words.hide_phones(row["body"]),
        "why": why,
        "guesses": acts,
        "day": signals.get("rules_day") if acts else None,
        "slot": signals.get("rules_slot") if acts else None,
    }


def _why(conv: dict, writes: list[dict], about: str | None, last: dict | None, waits: bool) -> tuple[str, str]:
    """Why a case is at the desk and what to do next."""
    reason = conv["desk_reason"]
    taken = conv["owner"] != "bot"
    why, step = WHY[reason], TAKEN.get(reason, NEXT[reason]) if taken else NEXT[reason]
    changes = [w for w in writes if w["op"] != "opt_out"]
    code = changes[-1]["error_code"] if changes and changes[-1]["state"] != "succeeded" else None
    if reason == "serious":
        why = words.ABOUT.get(about, why)
    elif reason == "write_unknown" and code == "gave_up" and changes[-1]["state"] == "cancelled":
        why = "A change was never sent, because the courier system did not answer."
        step = "Nothing was sent. You can book now." if taken else "Nothing was sent. Take over, and you can book now."
    elif reason == "write_rejected" and code in PARCEL_GONE:
        why = PARCEL_GONE[code]
        step = "Do not book. Ask the courier about this parcel, and tell the customer."
    elif reason == "write_rejected" and changes and changes[-1]["state"] == "rejected":
        why = refused(changes[-1])
    elif reason == "unclear" and last and last["why"] == "unreadable":
        why = STOPPED["unreadable"]
    elif reason == "no_reply" and waits:
        why = "The customer wrote and got no answer."
        step = "Reply now." if taken else "Take over and reply."
    elif reason == "no_reply" and conv["reminder_sent_at"]:
        why = "No reply, even after the reminder."
    elif reason == "no_reply":
        why = "The customer did not go on."
    return why, step


def _action(conv: dict, stuck: bool, waits: bool) -> str | None:
    """The one button beside the next step. None: there is nothing to press, or the booking form is the next step."""
    reason = conv["desk_reason"]
    if not reason:
        return None
    if conv["owner"] == "bot":
        return "take_over"
    if stuck:
        return "recheck"
    if reason == "no_reply" and not waits:
        return "phone"
    return "close" if reason == "call_first" else None


def _state(conv: dict, writes: list[dict], stuck: bool) -> dict:
    """The band of the parcel's label: how the delivery stands, and nothing about the desk. Green only when the courier
    system has confirmed."""
    if conv["suppressed"]:
        return {"colour": "red", "headline": "Opted out"}
    if stuck:
        return {"colour": "amber", "headline": "Change not confirmed"}
    if conv["phase"] == "WRITING" or any(w["state"] in UNSETTLED and w["op"] != "opt_out" for w in writes):
        return {"colour": "amber", "headline": "Change sent, not confirmed yet"}
    if conv["outcome"] == "returned" or conv["phase"] == "RETURNING":
        return {"colour": "green", "headline": "Return recorded"}
    if conv["outcome"] == "booked" or conv["phase"] == "BOOKED":
        ours = [w["body"] for w in writes if w["op"] == "reattempt" and w["state"] == "succeeded"]
        slot = ours[-1] if ours else (conv["shipment"] or {}).get("next_attempt") or {}
        if slot.get("date") and slot.get("slot"):
            return {"colour": "green", "headline": dates.label_en(date.fromisoformat(slot["date"]), slot["slot"]), "booked": True}
        return {"colour": "green", "headline": "Delivery booked"}
    return {"colour": "amber", "headline": "No new delivery booked"}


def card(
    conv: dict,
    writes: list[dict],
    read_back: dict | None,
    override_by: str | None,
    also: list[str] = (),
    about: str | None = None,
    last: dict | None = None,
    waits: bool = False,
    undone: bool = False,
) -> dict:
    """`writes` are this chat's writes, oldest first. `override_by` is who kept chatting after a STOP. `also` are the
    other reasons of the case, `about` says what a serious report is about, `last` is the customer's message to look at
    with its reading, and `waits` is true if nobody has answered the customer. `undone`: a manager took a STOP back."""
    owner, reason = conv["owner"], conv["desk_reason"]
    open_write = any(w["state"] in UNSETTLED for w in writes)
    stuck_write = any(w["state"] == "needs_human" for w in writes)

    if conv["suppressed"]:
        why, step = "The customer opted out.", "Do not contact this customer."
    elif conv["stop_requested_at"]:
        why = f"The customer asked to stop while {words.person(owner)} runs the chat."
        step = "Answer the pop-up: opt out, or override only if this was not a real STOP."
    elif reason:
        why, step = _why(conv, writes, about, last, waits)
    elif owner != "bot":
        why = f"{words.person(owner)} took this chat over."
        step = "Reply or book, then hand it back or close it."
        if conv["phase"] in ("BOOKED", "RETURNING"):
            step = "Tell the customer if they do not know yet, then close the case."
    elif conv["phase"] in ("BOOKED", "RETURNING", "CLOSED_POLITELY"):
        why = f"Not with the desk. {words.PHASE[conv['phase']]}."
        step = "Nothing to do."
    else:
        why = "Not with the desk. The bot is handling it."
        step = "Nothing to do unless you want to jump in."
    if undone:  # a manager took the STOP back
        why = "The customer's opt-out was taken back. The courier system still refuses every change for this parcel."
        step = "Write to them, and arrange the rest with the courier yourself. Then close the case."
        step = step if owner != "bot" else f"Take over. {step}" if reason else "Nothing to do."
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

    not_done, mind = [], []  # `mind` is what nothing else on the page says
    for w in writes:
        name = words.OP[w["op"]]
        if w["state"] in UNSETTLED:
            not_done.append(f"{name} sent, not confirmed yet.")
        elif w["state"] == "needs_human":
            not_done.append(f"{name} is not confirmed. A person must check it with the courier.")
        elif w["state"] == "rejected":
            not_done.append(f"{name} refused by the courier system: {words.refusal(w['error_code'])}.")
        elif w["state"] == "cancelled" and w["error_code"] == "gave_up":
            not_done.append(f"{name} was not sent.")
        elif w["state"] == "cancelled" and w["error_code"] == "taken_over":
            mind.append(f"{name} was agreed, but it was not sent, because a person took the chat over. Book it again.")
    if read_back:
        mind.append(f"{words.OP[read_back['op']]} read back to the customer, no yes yet.")
    if conv["suppressed"]:
        if not any(w["op"] == "opt_out" and w["state"] == "succeeded" for w in writes):
            mind.append("The courier system has not confirmed the opt-out yet.")
    elif conv["outcome"] is None and conv["phase"] == "BOOKED":  # by phone, or by the courier
        slot = (conv["shipment"] or {}).get("next_attempt") or {}
        when = ""
        if slot.get("date") and slot.get("slot"):
            when = f" for {dates.label_en(date.fromisoformat(slot['date']), slot['slot'])}"
        done.append(f"The courier system shows a new delivery{when}. It was not booked in this chat.")
    elif conv["outcome"] is None and conv["phase"] == "RETURNING":
        done.append("The courier system shows a return to the seller. It was not recorded in this chat.")
    elif conv["outcome"] is None:
        not_done.append("No new delivery booked and no return recorded.")
    if conv["first_contact_at"] is None and not conv["suppressed"] and last is None:
        not_done.append("The customer has not been contacted yet.")

    warnings = []
    if open_write:
        warnings.append("A write is still being confirmed. Do not book again.")
    if stuck_write:
        warnings.append("A change was never confirmed. Check it with the courier before booking.")
    return {
        "why": why,
        "done": done,
        "not_done": [*not_done, *mind],
        "mind": mind,
        "next": step,
        "action": None if conv["suppressed"] or conv["stop_requested_at"] or open_write else _action(conv, stuck_write, waits),
        "state": _state(conv, writes, stuck_write),
        "warnings": warnings,
        "also": list(also),
        "heard": heard(last),
    }
