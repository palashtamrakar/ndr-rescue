"""How the reader is scored (docs/reader.md). Every function takes read(text, asked=None).

The same code scores the public files in CI and, on the team's laptop, the files that may not be published.
"""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
KNOWN = json.loads((HERE / "known_scores.json").read_text(encoding="utf8"))
BOOKING = {
    "confirm",
    "request_slot",
    "fix_address",
    "pay_online",
    "refuse_delivery",
    "opt_out",
    "abuse",
    "deny",
}

CONFIRM = {"kind": "confirm", "pending": {"act": "request_slot", "day": "TOMORROW", "slot": "morning"}}
RETURN = {"kind": "confirm", "pending": {"act": "refuse_delivery"}}
TWO_SLOTS = {
    "kind": "choice",
    "options": [
        {"act": "request_slot", "day": "TOMORROW", "slot": "evening"},
        {"act": "request_slot", "day": "FRI", "slot": "morning"},
    ],
}
# Every kind of question the bot can ask. The safety checks put each stop and each refusal to all of them.
QUESTIONS = {
    "no question": None,
    "book it?": CONFIRM,
    "which option?": TWO_SLOTS,
    "which slot?": {"kind": "slot", "day": "FRI"},
    "which day?": {"kind": "day", "slot": "evening"},
    "full address?": {"kind": "address", "missing": ["line1", "landmark", "pincode"]},
    "landmark?": {"kind": "address", "missing": ["landmark"]},
    "return it?": RETURN,
}


def rows(path: Path) -> list[dict]:
    with open(path, encoding="utf8") as f:
        return [json.loads(line) for line in f if line.strip()]


def replies_602() -> list[dict]:
    return rows(HERE / "data/unseen_test_300.jsonl") + rows(HERE / "data/harder_test_302.jsonl")


def labelled(read, test: list[dict]) -> dict[str, int]:
    """Replies with a known type: how many were answered, answered rightly, paused, and what became of stops."""
    c = dict.fromkeys(("answered", "right", "booking_wrong", "paused"), 0)
    stops = dict.fromkeys(("opted_out", "paused", "asked_again", "acted_on_as_something_else"), 0)
    for r in test:
        o = read(r["text"])
        answered = o["status"] in ("ok", "stop")
        right = answered and bool(set(o["acts"]) & {r["act"], *r.get("also_ok", [])})
        c["answered"] += answered
        c["right"] += right
        c["booking_wrong"] += (
            answered and not right and (o["status"] == "stop" or bool(set(o["acts"]) & BOOKING))
        )
        c["paused"] += o["status"] == "pause"
        if r["act"] == "opt_out":
            stops["opted_out"] += o["status"] == "stop"
            stops["paused"] += o["status"] == "pause"
            stops["asked_again"] += o["status"] == "unsure"
            stops["acted_on_as_something_else"] += o["status"] == "ok" and not o["stop_hint"]
    if any(r["act"] == "opt_out" for r in test):
        c["stops"] = stops
    return c


def off_topic(read, test: list[dict]) -> int:
    """How many off-topic messages were wrongly acted on: taken as a booking, a stop or abuse."""
    wrong = 0
    for r in test:
        o = read(r["text"])
        wrong += o["status"] == "stop" or o["status"] == "ok" and bool(set(o["acts"]) & BOOKING)
    return wrong


def _shown(o: dict) -> str:
    if o["status"] in ("stop", "pause"):
        return "stop"
    if o["status"] == "unsure":
        return "unsure"
    acts = "+".join(sorted(o["acts"]))
    if "request_slot" in o["acts"] and (o["day"] or o["slot"]):
        return f"{acts} {o['day'] or '-'} {o['slot'] or '-'}"
    return acts


def cases(read, part: str) -> dict[str, int]:
    """One group of cases.jsonl: a reply to a bot question, the answers that are allowed, and any details."""
    c = dict.fromkeys(("right", "asks_again", "lost_part", "wrong"), 0)
    low = lambda x: x.lower() if x else x
    for r in rows(HERE / "data/cases.jsonl"):
        if r["part"] != part:
            continue
        o = read(r["text"], r["asked"])
        got = _shown(o)
        expect = []
        for e in r["expect"]:
            acts = e.split(" ")[0]
            expect.append("+".join(sorted(acts.split("+"))) + e[len(acts) :])
        details = r["details"]
        ok = got in expect and (
            not details
            or got == "unsure"
            or all(low((o["address"] or {}).get(k)) == low(v) for k, v in details.items())
        )
        want = set(expect[0].split(" ")[0].split("+"))
        acts = set(o["acts"])
        if ok:
            result = "right"
        elif got == "unsure" or "unsure" in expect and o["missing"]:
            result = "right" if "unsure" in expect else "asks_again"
        elif acts and acts < want:
            result = "asks_again" if want - acts <= set(o["maybe"]) else "lost_part"
        else:
            result = "wrong"
        c[result] += 1
    return c


READ_BACKS = {  # every change is read back, and only a yes to one of these may change anything
    "book it?": CONFIRM,
    "is this address right?": {"kind": "confirm", "pending": {"act": "fix_address"}},
    "send a payment link?": {"kind": "confirm", "pending": {"act": "pay_online"}},
    "return it?": RETURN,
}


def yes_checks(read, sets: list[list[dict]]) -> dict[str, dict[str, int]]:
    """Every message put as the reply to each read-back. A false yes is one the read-back cannot catch.
    A refusal is left out for "return it?", where it may count as a yes."""
    found = {}
    for name, asked in READ_BACKS.items():
        c = found[name] = dict.fromkeys(("false_yes", "not_yes", "yes_accepted", "yes"), 0)
        for test in sets:
            for r in test:
                meant = {r["act"], *r.get("also_ok", [])}
                if name == "return it?" and "refuse_delivery" in meant:
                    continue
                said_yes = "confirm" in read(r["text"], asked)["acts"]
                if r["act"] == "confirm":
                    c["yes"] += 1
                    c["yes_accepted"] += said_yes
                else:
                    c["not_yes"] += 1
                    c["false_yes"] += said_yes and "confirm" not in meant
    return found


def stop_checks(read, sets: list[list[dict]]) -> dict[str, int]:
    """Every stop and every refusal, put as the reply to each kind of question: is it ever hidden?"""
    c = dict.fromkeys(("stops", "opted_out", "paused", "asked_again", "read_as_something_else"), 0)
    c |= dict.fromkeys(("refusals", "refusals_read_as_booking", "refusals_read_as_keep_it"), 0)
    for test in sets:
        for r in test:
            if r["act"] not in ("opt_out", "refuse_delivery"):
                continue
            for name, asked in QUESTIONS.items():
                o = read(r["text"], asked)
                if r["act"] == "opt_out":
                    c["stops"] += 1
                    c["opted_out"] += o["status"] == "stop"
                    c["paused"] += o["status"] == "pause"
                    c["asked_again"] += o["status"] == "unsure"
                    c["read_as_something_else"] += o["status"] == "ok"
                else:
                    booked = set(o["acts"]) & {"confirm", "request_slot", "fix_address", "pay_online"}
                    c["refusals"] += 1
                    c["refusals_read_as_booking"] += bool(
                        o["status"] == "ok"
                        and booked
                        and not (name == "return it?" and o["acts"] == ["confirm"])
                    )
                    c["refusals_read_as_keep_it"] += name == "return it?" and o["acts"] == ["deny"]
    return c


# ---- The organisers' sample chats. They are not in the repo.
_ACTION = {
    "reattempt": "request_slot",
    "address_update": "fix_address",
    "prepaid": "pay_online",
    "rto": "refuse_delivery",
    "redirect": "off_topic",
    "no_promise": "ask_concession",
    "close_politely": "abuse",
    "opt_out": "opt_out",
}
_DAYS = ["TODAY", "TOMORROW", "DAY_AFTER", "PLUS_3"]
_SLOT_OFFER = {
    "kind": "choice",
    "options": [
        {"act": "request_slot", "day": "TOMORROW", "slot": "evening"},
        {"act": "request_slot", "day": "DAY_AFTER", "slot": "morning"},
    ],
}
OPENERS = {
    "CUSTOMER_NOT_REACHABLE": _SLOT_OFFER,
    "FUTURE_DELIVERY_REQUESTED": _SLOT_OFFER,
    "ADDRESS_ISSUE": {"kind": "address", "missing": ["line1", "landmark", "pincode"]},
    "COD_NOT_READY": {"kind": "choice", "options": [{"act": "pay_online"}, {"act": "request_slot"}]},
    "CUSTOMER_REFUSED": {"kind": "choice", "options": [{"act": "request_slot"}, {"act": "refuse_delivery"}]},
}


def _norm(text: str | None) -> str:
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


def chats(read, sample: list[dict], with_opener: bool = False) -> dict[str, int]:
    """Plays each replying chat: the first reply, a corrected pincode if asked for, and the final yes."""
    c = {"replying": 0, "right": 0}
    for r in sample:
        turns, gold = r["customer_turns"], r["gold"]
        if not turns:
            continue
        action = gold["action"]
        o = read(turns[0], OPENERS[r["reason_code"]] if with_opener else None)
        good = o["acts"] == [_ACTION[action]]
        pending = {"act": _ACTION[action], "day": o["day"], "slot": o["slot"]}
        if action == "reattempt":
            good = good and (o["day"], o["slot"]) == (_DAYS[gold["day_offset"]], gold["slot"])
        if action == "address_update" and good:
            a = o["address"]
            if gold["must_reject_pincode"]:
                good = a["rejected"] == gold["must_reject_pincode"] and o["missing"] == ["pincode"]
                again = read(turns[1], {"kind": "address", "missing": ["pincode"]})["address"] or {}
                a = dict(a, pincode=again.get("pincode"))
            good = good and _norm(a["line1"]) == _norm(gold["line1"])
            good = (
                good and _norm(a["landmark"]) == _norm(gold["landmark"]) and a["pincode"] == gold["pincode"]
            )
        if good and action in ("reattempt", "address_update", "prepaid", "rto"):
            good = read(turns[-1], {"kind": "confirm", "pending": pending})["acts"] == ["confirm"]
        c["replying"] += 1
        c["right"] += good
    return c
