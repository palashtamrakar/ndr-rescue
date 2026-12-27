"""Decides the next state, the reply and at most one action. No input or output, so every row of the table in
docs/system-design.md, section 8, can be tested without a database. Row numbers below are the ones in that table."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any
from uuid import UUID

from chat import house, questions
from chat.questions import ANOTHER_TIME, PARTS, YES_NO, Starts
from core import dates
from core.clock import IST
from core.types import ACT_TO_OP, SLOTS, PincodeResult, Question, QuestionOption, Reading, WriteResult

REQUESTS = ("request_slot", "fix_address", "pay_online", "refuse_delivery")
BOT_MAY_RESUME = ("no_reply", "unclear", "fixed_no_slot")  # desk reasons where the bot still answers
# Here it still takes a clear new request, and is silent otherwise. Who asked for a person keeps their place in the
# desk's queue meanwhile. Never add "write_unknown": a second action could book the parcel twice.
STILL_HELPS = ("write_rejected", "action_not_allowed", "costly_return", "asked_human")
# Going in circles: how often the same answer may come, and how many messages may pass without a recorded change,
# before a person takes over.
SAME_ANSWER, MESSAGES = 3, 8
SMALL_TALK = {"greeting": "hello", "thanks": "welcome", "trouble": "sorry_trouble"}  # the reader's `why`
WAITING = ("AWAITING_CUSTOMER", "COLLECTING", "AWAITING_CONFIRMATION", "SLOT_OFFERED")
PERSON = QuestionOption("ask_human")
GIVE_UP = 3  # messages in a row that were not understood
BAD_PIN = {"BAD_PINCODE": "pincode_unknown", "NOT_SERVICEABLE": "pincode_not_served"}
BAD_SLOT = ("past", "too_late", "sunday", "slot_started", "bad_slot")
SETTLED_ELSEWHERE = ("already_booked", "returned")  # someone else booked or returned it since the read-back
# While a pincode waits to be checked, these messages have it checked first. What they ask for is kept for after it
LOOK_AGAIN = (None, "confirm", "off_topic", "delivery_question", "request_slot", "pay_online")
REASONS = {
    "CUSTOMER_NOT_REACHABLE": "reason_not_reached", "FUTURE_DELIVERY_REQUESTED": "reason_later",
    "ADDRESS_ISSUE": "reason_address", "COD_NOT_READY": "reason_cash", "CUSTOMER_REFUSED": "reason_refused",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class View:
    """Everything the engine may know about a chat."""

    phase: str
    now: datetime
    starts: Starts = field(default_factory=lambda: dates.SLOT_STARTS)
    desk_reason: str | None = None
    question: Question | None = None
    proposal: dict | None = None  # id, op, payload, readback_seq, while it waits for a yes
    # address, date, slot, also, fixed, return_shown, closed, offer, loop, wants_person, call_first
    draft: dict = field(default_factory=dict)
    unsure_count: int = 0
    reason_code: str = ""
    allowed: tuple[str, ...] = tuple(ACT_TO_OP.values())
    cod: bool = True  # cash is still due at the door
    costly: bool = False  # worth so much that a person confirms its return
    link: str | None = None  # the payment link, if one was sent
    link_sent: bool = False
    recorded: dict | None = None  # what the TMS has now: {"op": "reattempt", "date", "slot"} or {"op": "rto"}
    held: bool = False  # the holding line was already sent
    stuck: bool = False  # a change was never confirmed. A person must check it before anything else can happen
    ask_only: bool = False


# ---- What can happen
@dataclass(frozen=True, slots=True)
class Started:
    pass


@dataclass(frozen=True, slots=True)
class Heard:
    reading: Reading
    seq: int
    today: date  # the Indian date when the message arrived: "tomorrow" is counted from here
    not_ordered: bool = False
    unit: str | None = None  # house, flat or plot, if the customer named just one of them
    report: str | None = None  # safety, fraud, legal, damage or money: chat/serious.py
    doubt: bool = False  # "is this a scam?"
    bot: bool = False  # "are you a robot?"
    stale: bool = False  # an older question was on the screen when this was sent
    wants_link: bool = False  # asks for the payment link
    why: bool = False  # asks why the parcel did not come
    call_first: bool = False  # "call me before coming". The reading is of the rest of the message


@dataclass(frozen=True, slots=True)
class PincodeChecked:
    result: PincodeResult | None  # None: the courier system did not answer


@dataclass(frozen=True, slots=True)
class Written:
    op: str
    payload: dict
    result: WriteResult


Event = Started | Heard | PincodeChecked | Written


# ---- What to do about it
@dataclass(frozen=True, slots=True)
class CheckPincode:
    pincode: str


@dataclass(frozen=True, slots=True)
class Commit:
    proposal_id: UUID


@dataclass(frozen=True, slots=True)
class Say:
    key: str  # a template
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Decision:
    """An open proposal lives only as long as `question` is its read-back. Any other question voids it."""

    phase: str
    say: tuple[Say, ...] = ()
    question: Question | None = None
    propose: tuple[str, dict] | None = None  # a new action to save. `question` is its read-back
    action: CheckPincode | Commit | None = None
    draft: dict = field(default_factory=dict)
    unsure_count: int = 0
    desk: str | None = None
    also: str | None = None  # a second reason for the desk
    about: str | None = None  # what was reported, for the reason "serious"
    stop_check: bool = False
    opted_out: bool = False  # the TMS says this customer opted out: go silent
    taken: str = "answered"


def S(key: str, **params: Any) -> Say:
    return Say(key, params)


def decide(v: View, e: Event) -> Decision:
    if isinstance(e, Heard):
        v = _one_more(v)
        d = _checked(v, e)
    elif isinstance(e, Started):
        d = _opener(v)
    elif isinstance(e, PincodeChecked):
        d = _pincode(v, e.result)
    else:
        d = _then_a_person(v, _written(v, e))
    if v.ask_only and d.question:
        d = _with_numbers(v, d, by_customer=isinstance(e, Heard))
    harmless = isinstance(e, Heard) and v.phase in ("BOOKED", "RETURNING") and _small(e, e.reading["acts"])
    return d if isinstance(e, Started) or harmless else _no_circles(v, d)


# ---- Going in circles
def _one_more(v: View) -> View:
    loop = v.draft.get("loop") or {}
    return replace(v, draft=v.draft | {"loop": loop | {"messages": loop.get("messages", 0) + 1}})


def _no_circles(v: View, d: Decision) -> Decision:
    """The second time in a row that a customer gets the same answer, it offers a person. The third time, or after many
    messages without a recorded change, a person takes over. A recorded change empties the count with the draft."""
    if d.action or d.desk or not d.say or "loop" not in d.draft or d.phase in ("WRITING", "CLOSED_POLITELY"):
        return d
    if d.say[0].key == "holding":
        return d
    loop, key = d.draft["loop"], " ".join(f"{s.key}{sorted(s.params.items())}" for s in d.say)
    same = loop.get("same", 1) + 1 if loop.get("answer") == key else 1
    many = loop["messages"] >= MESSAGES and not d.propose  # a new read-back is worth one more try
    d = replace(d, draft=d.draft | {"loop": {"messages": loop["messages"], "answer": key, "same": same}})
    if same >= SAME_ANSWER or many:
        d.draft["loop"]["messages"] = 0
        return _give_up(replace(v, draft=d.draft), d.question)
    return replace(d, question=_with_person(d.question)) if same > 1 and d.question else d


def _with_person(q: Question) -> Question:
    """The same choices, with "Talk to a person" last. An address is typed, so it has no list."""
    if q.kind == "address" or PERSON in q.options:
        return q
    return replace(q, options=(*q.options[:8], PERSON))


def _give_up(v: View, q: Question | None = None, *say: Say) -> Decision:
    """A person takes over. The choices stay open, so a late "1" still works. A read-back does not."""
    if v.phase in ("BOOKED", "RETURNING"):  # never a reason where the bot goes on: it could book a second time
        return _d(v, "NEEDS_DESK", S("desk_human"), desk="change_after_booking", taken="handed_over")
    if v.phase == "NEEDS_DESK" and v.desk_reason == "unclear":
        return replace(_hold(v), question=q, unsure_count=v.unsure_count + 1)
    q = _with_person(q) if q and q.kind != "confirm" else None
    d = _d(v, "NEEDS_DESK", *(say or [S("desk_unclear")]), question=q, desk="unclear", taken="handed_over")
    return replace(d, unsure_count=GIVE_UP)


# ---- A customer message
def _checked(v: View, e: Heard) -> Decision:
    r, acts = e.reading, list(e.reading["acts"])
    if v.phase == "OPTED_OUT":
        return _d(v, v.phase, taken="none")
    if r["status"] in ("stop", "pause") or "opt_out" in acts:  # the service handles these first
        return _d(v, "NEEDS_DESK", desk="stop_check", stop_check=True, taken="paused")
    if r["status"] != "ok" or v.ask_only and r["choice"] is None:
        acts = []
    if len(acts) > 1:
        acts = [a for a in acts if a not in ("confirm", "deny", "off_topic")]
    if not r["stop_hint"]:
        if e.report:
            return _reported(v, e)
        return _call_first(v, e, acts) if e.call_first else _heard(v, e, acts)
    # A hint of stop: one reply that needs no answer, then silence until a person has looked.
    last = _heard(v, e, acts[:1]) if acts[:1] == ["abuse"] else _d(v, "NEEDS_DESK", S("desk_human"))
    more = {"also": "serious", "about": e.report} if e.report else {}
    return replace(last, phase="NEEDS_DESK", question=None, desk="stop_check", stop_check=True, **more)


def _call_first(v: View, e: Heard, acts: list[str]) -> Decision:
    """ "Call me before coming". The courier has no field for it, so the parcel is booked and then the desk gets the wish.
    It never stops the chat, and the bot promises no call."""
    known = v.draft.get("call_first")
    if v.phase == "BOOKED" and not slot_over(v):
        d = _settled(v, e, acts)
        if d.desk:
            return replace(d, also="call_first")
        return _d(v, "NEEDS_DESK", *_recorded(v), S("call_told"), desk="call_first", taken="handed_over")
    if v.phase not in ("RETURNING", "BOOKED") and not v.draft.get("closed"):
        v = replace(v, draft=v.draft | {"call_first": True})
    open_ = v.phase in WAITING or v.phase == "NEW" or v.phase == "NEEDS_DESK" and v.desk_reason in BOT_MAY_RESUME
    if open_ and not acts and not v.stuck and not v.draft.get("unchecked"):
        return _repeat(v, S("call_noted"))
    d = _heard(v, e, acts)
    return d if known or not open_ or not d.question or d.desk else replace(d, say=(S("call_noted"), *d.say))


def _reported(v: View, e: Heard) -> Decision:
    """Safety, fraud, the law, damage or money: a person, at once and in every state."""
    if v.phase == "WRITING":
        return _person_later(v, "serious", e.report)
    told = v.phase == "NEEDS_DESK" and v.desk_reason not in BOT_MAY_RESUME
    d = _hold(v) if told else _d(v, "NEEDS_DESK", S("desk_human"))
    return replace(d, desk="serious", about=e.report, taken="handed_over")


def _person_later(v: View, reason: str, about: str | None = None) -> Decision:
    """A change is still being confirmed, and its result would close the case. So the wish waits for the result."""
    kept = v.draft.get("wants_person")
    wish = kept if kept and kept["reason"] == "serious" else {"reason": reason, "about": about}
    return _d(v, v.phase, S("still_writing"), S("desk_human"), draft=v.draft | {"wants_person": wish})


def _then_a_person(v: View, d: Decision) -> Decision:
    """The result is known now, so the person that was asked for takes over."""
    wish = v.draft.get("wants_person")
    if not wish or not d.say or d.phase in ("WRITING", "OPTED_OUT"):
        return d
    if v.desk_reason == "asked_human" and d.question and not d.desk:  # the case is open, and the bot still helps
        return replace(d, draft=d.draft | {"wants_person": wish})
    results = tuple(s for s in d.say if s.key.startswith(("done_", "tip_", "not_booked", "desk_", "recorded_", "call_")))
    told = d.desk and d.desk != "call_first"  # that somebody will answer
    return Decision(
        "NEEDS_DESK", results if told else (*results, S("desk_human")), draft=_without(d.draft, "wants_person"),
        desk=d.desk or wish["reason"], also=wish["reason"] if d.desk else None, about=wish["about"],
        taken="handed_over",
    )  # fmt: skip


def _heard(v: View, e: Heard, acts: list[str]) -> Decision:
    act = acts[0] if acts else None
    if v.stuck and v.phase not in ("NEEDS_DESK", "BOOKED", "RETURNING"):
        return _d(v, "NEEDS_DESK", S("desk_unconfirmed"), desk="write_unknown", taken="handed_over")
    unchecked = v.draft.get("unchecked")
    if unchecked:
        v = replace(v, draft=_without(v.draft, "unchecked"))
    if v.phase == "WRITING":  # 1
        return _person_later(v, "asked_human") if act == "ask_human" else _d(v, v.phase, S("still_writing"))
    helps = v.desk_reason in STILL_HELPS and act in REQUESTS and not v.recorded
    if v.phase == "NEEDS_DESK" and v.desk_reason not in BOT_MAY_RESUME and not helps:  # 2
        if act != "ask_human":
            return _hold(v)
        first = v.desk_reason in STILL_HELPS and v.desk_reason != "asked_human"
        told = _d(v, v.phase, S("desk_human")) if first else _hold(v)
        return replace(told, desk="asked_human", taken="handed_over")
    if v.phase == "NEEDS_DESK" and v.desk_reason == "asked_human":  # it helps, and the desk keeps the case
        v = replace(v, draft=v.draft | {"wants_person": {"reason": "asked_human", "about": None}})
    if e.not_ordered:  # said once, it still counts when the parcel is sent back some messages later
        v = replace(v, draft=v.draft | {"not_ordered": True})
    if e.reading["why"] == "too_long":
        return _give_up(v, None, S("desk_human"))
    if e.wants_link and v.link_sent and act not in (*REQUESTS[:2], "refuse_delivery", "ask_human", "abuse"):
        link = S("status_link", link=v.link)
        if v.phase in ("BOOKED", "RETURNING") or v.draft.get("closed"):
            return _d(v, v.phase, link)
        return _repeat(v, link)
    if v.phase in ("BOOKED", "RETURNING") or v.draft.get("closed"):  # 3, 4
        return _settled(v, e, acts)
    if e.stale and (e.reading["choice"] is not None or acts in (["confirm"], ["deny"])):
        return _repeat(v)  # the answer belongs to an older question, so this one is asked again
    if e.bot and act in (None, "ask_human", "off_topic", "delivery_question"):  # the truth, and a person if they like
        d = _repeat(v, S("i_am_a_bot"))
        return replace(d, question=_with_person(d.question))
    if e.doubt and act not in (*REQUESTS, "ask_human"):  # "is this a scam?" Who we are, and a person if they like
        d = _repeat(v, S("opener"), S("safety"))
        return replace(d, question=_with_person(d.question))
    if act == "confirm" and v.phase == "NEEDS_DESK" and not v.question and v.draft.get("offer"):
        return _offer_again(v)
    if act == "deny" and v.phase == "NEEDS_DESK" and not v.question and v.draft.get("offer"):
        return _offer(replace(v, draft=_without(v.draft, "offer")), S("denied"))
    if act == "abuse":  # 5
        return _d(v, "CLOSED_POLITELY", S("closed_politely"))
    if act == "ask_human":  # 6
        return _d(v, "NEEDS_DESK", S("desk_human"), desk="asked_human", taken="handed_over")
    if act == "ask_concession":  # 7
        return _no_concession(v)
    if unchecked and v.phase == "COLLECTING" and act in LOOK_AGAIN:  # "ok", "try again", "hello?", "tomorrow evening"
        later = _keep_for_later(v, e, acts) | ({"also": "pay_online"} if act == "pay_online" and _can_pay(v) else {})
        v = replace(v, draft=later | {"address": v.draft["address"] | {"pincode": unchecked}})
        return _d(v, "COLLECTING", question=v.question, action=CheckPincode(unchecked))
    if e.reading["why"] == "language":  # the same question, in the language they asked for
        return _repeat(v)
    if act == "off_topic":  # 8
        return _repeat(v, S(SMALL_TALK.get(e.reading["why"], "off_topic")))
    if act == "delivery_question":  # 9
        return _repeat(v, *_status(v, e.why))
    if act == "confirm" and _valid_yes(v, e):  # 10
        return _yes(v)
    if act == "deny" and v.phase == "AWAITING_CONFIRMATION":  # 11
        return _no(v)
    if act == "deny" and _asks_address(v) and (v.draft.get("address") or e.reading["why"] == "part_unknown"):
        return _part_unknown(v)
    if act == "deny" and v.phase == "SLOT_OFFERED":  # 12
        return _d(v, "NEEDS_DESK", S("desk_no_slot"), desk="fixed_no_slot", taken="handed_over")
    if act in REQUESTS:  # 13 to 18
        if ACT_TO_OP[act] not in v.allowed:
            return _d(v, "NEEDS_DESK", S("desk_not_allowed"), desk="action_not_allowed", taken="handed_over")
        extra = (S("no_concession"),) if "ask_concession" in acts else ()
        extra += _status(v, e.why) if "delivery_question" in acts else ()
        handler = {
            "request_slot": _slot,
            "fix_address": _address,
            "pay_online": _pay,
            "refuse_delivery": _refuse,
        }
        d = handler[act](v, e, acts)
        return replace(d, say=extra + d.say) if extra and not d.action else d
    return _unclear(v, e.reading)  # 19


def _hold(v: View) -> Decision:
    return _d(v, v.phase, taken="none") if v.held else _d(v, v.phase, S("holding"))


def _offer_again(v: View) -> Decision:
    """A late yes to a read-back that had been given up. It is read back once more, and never acted on directly."""
    op, payload = v.draft["offer"]["op"], v.draft["offer"]["payload"]
    late = _slot_problem(v, payload) if op == "reattempt" else None
    v = replace(v, draft=_without(v.draft, "offer"))
    if op not in v.allowed or op == "payment_mode" and not _can_pay(v):
        return _repeat(v)
    return _offer(v, S(late, **_limit(v))) if late else _propose(v, op, payload)


def _small(e: Heard, acts: list[str]) -> bool:
    """Thanks, a greeting, the name of a language or a plain ok: nobody has to do anything."""
    return e.reading["why"] in ("greeting", "thanks", "language") or acts == ["confirm"]


def slot_over(v: View) -> bool:
    """The booked time has passed, so the parcel is delivered or something went wrong. A slot ends where the next one
    starts, the last one at the end of the day."""
    if v.phase != "BOOKED" or not v.recorded or v.recorded["op"] != "reattempt":
        return False
    now, day, later = v.now.astimezone(IST), v.recorded["date"], SLOTS[SLOTS.index(v.recorded["slot"]) + 1 :]
    return day < now.date() or day == now.date() and bool(later) and now.time() >= v.starts[later[0]]


def _settled(v: View, e: Heard, acts: list[str]) -> Decision:
    if slot_over(v):
        if _small(e, acts):
            return _d(v, v.phase, S("hello" if e.reading["why"] in ("greeting", "language") else "welcome"))
        why = "asked_human" if "ask_human" in acts else "change_after_booking"
        return _d(v, "NEEDS_DESK", S("desk_human"), desk=why, taken="handed_over")
    if e.doubt and not any(a in REQUESTS or a == "ask_human" for a in acts):
        return _d(v, v.phase, S("opener"), S("safety"), *_recorded(v))
    if e.bot:
        return _d(v, v.phase, S("i_am_a_bot"), *_recorded(v))
    changed = [a for a in acts if a in REQUESTS and not _same_as_recorded(v, e, a)]
    if "ask_human" in acts:
        return _d(v, "NEEDS_DESK", *_recorded(v), S("desk_human"), desk="asked_human", taken="handed_over")
    if changed:
        say = (*_recorded(v), S("desk_change"))
        return _d(v, "NEEDS_DESK", *say, desk="change_after_booking", taken="handed_over")
    # After a return only small talk, a question about the delivery and the same refusal need nobody. Anything else may
    # be a protest, and nothing brings the parcel back later.
    if v.phase == "RETURNING" and not _small(e, acts) and acts not in (["delivery_question"], ["refuse_delivery"]):
        return _d(v, "NEEDS_DESK", S("desk_change"), desk="change_after_booking", taken="handed_over")
    if acts[:1] == ["abuse"]:
        return _d(v, v.phase, S("closed_politely"))
    if e.reading["why"] in SMALL_TALK:
        return _d(v, v.phase, S(SMALL_TALK[e.reading["why"]]), *_recorded(v))
    due = [S("status_cash")] if acts[:1] == ["delivery_question"] and v.cod and v.phase == "BOOKED" else []
    return _d(v, v.phase, *_recorded(v), *due)


def _same_as_recorded(v: View, e: Heard, act: str) -> bool:
    now = v.recorded or {}
    if act == "refuse_delivery":
        return now.get("op") == "rto"
    if act != "request_slot" or now.get("op") != "reattempt":
        return False
    r = e.reading
    day = dates.resolve(r["day"], e.today)
    return (day == now["date"] if r["day"] else True) and r["slot"] in (None, now["slot"])


def _recorded(v: View) -> tuple[Say, ...]:
    if v.recorded is None:
        return (S("nothing_open"),)
    if v.recorded["op"] == "rto":
        return (S("recorded_return"),)
    return (S("recorded_booked", when=(v.recorded["date"], v.recorded["slot"])),)


def _no_concession(v: View) -> Decision:
    if v.phase == "AWAITING_CONFIRMATION":
        return _repeat(v, S("no_concession"))
    options = _allowed(v, (*questions.slots(v.now, v.starts), QuestionOption("refuse_delivery")))
    return _ask(v, _stay(v), Question("choice", options), S("no_concession"))


def _valid_yes(v: View, e: Heard) -> bool:
    """Only a yes to a read-back whose proposal is still open, sent after that read-back, counts."""
    q, p = v.question, v.proposal
    if v.phase != "AWAITING_CONFIRMATION" or not q or not p or q.proposal_id != p["id"]:
        return False
    return e.reading["acts"] == ["confirm"] and p["readback_seq"] is not None and e.seq > p["readback_seq"]


def _yes(v: View) -> Decision:
    late = _slot_problem(v, v.proposal["payload"]) if v.proposal["op"] == "reattempt" else None
    if late:
        return _offer(v, S(late, **_limit(v)))
    return _d(v, "WRITING", question=v.question, action=Commit(v.proposal["id"]))


def _no(v: View) -> Decision:
    op = v.proposal["op"] if v.proposal else None
    if op == "address":
        return _d(v, "COLLECTING", S("denied"), S("ask_change"), question=Question("address", missing=PARTS))
    fresh = replace(v, draft=_without(v.draft, "date", "slot"))
    if op == "payment_mode":
        return _slot_step(fresh, *_kept_slot(v.draft), None, S("denied"))
    if op == "reattempt":
        p = v.proposal["payload"]
        return _offer(fresh, S("denied"), exclude=((date.fromisoformat(p["date"]), p["slot"]),))
    return _offer(fresh, S("denied_return" if op == "rto" else "denied"))


# ---- Requests
def _slot(v: View, e: Heard, acts: list[str]) -> Decision:
    if _reads_back(v, "address", "payment_mode"):
        return _finish_this_first(v, e, acts)
    fresh = replace(v, draft=_without(v.draft, "date", "slot"))
    if _picked(v, e) == ANOTHER_TIME:
        if v.question.kind == "confirm" or _has_slots(v.question):
            return _ask(fresh, "COLLECTING", questions.which_day(None, v.now, v.starts))
        return _offer(fresh)
    if e.reading["why"] == "any_time":
        return _soonest(fresh, *_day_and_slot(v, e))
    return _slot_step(fresh, *_day_and_slot(v, e))


def _soonest(v: View, day: date | None, slot: str | None, problem: str | None) -> Decision:
    """ "Any time": reads back the first legal slot that fits what they did say. Today only if they said today."""
    q = questions.which_day(slot, v.now, v.starts)
    for d in [day] if day else [o.date for o in q.options if o.date > v.now.astimezone(IST).date()]:
        for s in [slot] if slot else SLOTS:
            if not problem and dates.check(d, s, v.now, v.starts) is None:
                return _propose(v, "reattempt", {"date": d.isoformat(), "slot": s})
    return _slot_step(v, day, slot, problem)


def _reads_back(v: View, *ops: str) -> bool:
    return v.phase == "AWAITING_CONFIRMATION" and v.proposal is not None and v.proposal["op"] in ops


def _finish_this_first(v: View, e: Heard, acts: list[str]) -> Decision:
    """A slot asked for while an address or payment is read back. Booking it now would lose that change, and
    after a booking it needs the desk. So keep the slot, and read it back next."""
    kept = replace(v, draft=_keep_for_later(v, e, acts))
    return replace(_repeat(kept, S("one_at_a_time")), taken="read_back")


def _day_and_slot(v: View, e: Heard) -> tuple[date | None, str | None, str | None]:
    """The real date and slot asked for, and a problem code if the day is out of reach."""
    r, q, picked = e.reading, v.question, _picked(v, e)
    if picked and picked.date:
        return picked.date, picked.slot, None
    day, slot = dates.resolve(r["day"], e.today), r["slot"]
    if r["day"] == "LATER_THAN_WINDOW":
        return None, slot, "too_late"
    if q and q.kind in ("slot", "day", "confirm"):  # a part the open question already settles
        day = day or (q.date if r["day"] is None else None)
        slot = slot or q.slot
    return day, slot, None


def _picked(v: View, e: Heard) -> QuestionOption | None:
    n, q = e.reading["choice"], v.question
    return q.options[n - 1] if q and n and 1 <= n <= len(q.options) else None


def _has_slots(q: Question | None) -> bool:
    return bool(q and any(o.date for o in q.options))


def _slot_step(
    v: View,
    day: date | None,
    slot: str | None,
    problem: str | None = None,
    *say: Say,
    asking: str = "COLLECTING",
) -> Decision:
    """Reads back a complete legal slot, asks for a missing part, or offers two legal slots."""
    if day and slot and not problem:
        payload = {"date": day.isoformat(), "slot": slot}
        problem = _slot_problem(v, payload)
        if not problem:
            return _propose(v, "reattempt", payload, *say)
    elif day and not problem:
        ask = questions.which_time(day, v.now, v.starts)
        if ask:
            return _ask(v, asking, ask, *say)
        problem = dates.check(day, "evening", v.now, v.starts)
    elif slot and not problem:
        return _ask(v, asking, questions.which_day(slot, v.now, v.starts), *say)
    return _offer(v, *say, *([S(problem, **_limit(v))] if problem else []), phase=asking)


def _kept_slot(draft: dict) -> tuple[date | None, str | None]:
    return date.fromisoformat(draft["date"]) if draft.get("date") else None, draft.get("slot")


def _slot_problem(v: View, payload: dict) -> str | None:
    return dates.check(date.fromisoformat(payload["date"]), payload["slot"], v.now, v.starts)


def _limit(v: View) -> dict:
    return {"last": questions.which_day(None, v.now, v.starts).options[-1].date}


def _address(v: View, e: Heard, acts: list[str]) -> Decision:
    given, before = e.reading["address"] or {}, v.draft.get("address", {})
    known = before | {k: given[k] for k in PARTS if given.get(k)}
    if given.get("street") and given["street"] not in f"{before.get('line1')} {before.get('street')}":
        known["street"] = ", ".join(x for x in (before.get("street"), given["street"]) if x)
    was = before.get("landmark")
    if given.get("landmark") and was and house.is_street(was) and not house.is_street(given["landmark"]):
        known["street"] = ", ".join(x for x in (known.get("street"), was) if x)  # they had sent the street as the landmark
    old, number = before.get("line1") or before.get("old"), house.only_number(given.get("line1"))
    line = house.swap(old, number, e.unit) if old and number else known.get("line1")
    unclear = bool(old and number and not line)
    if unclear and v.unsure_count:
        return _give_up(v, v.question)
    if unclear:  # "the number is 14", but which one? Ask for the whole line, and never lose the street
        known = _without(known, "line1") | {"old": old}
    elif line:
        street = known.get("street")  # sent in a message of its own, before or after the house number
        line = f"{line}, {street}" if street and street not in line else line
        known = _without(known, "old", "street") | {"line1": line}
    say = ()
    if given.get("rejected"):
        known.pop("pincode", None)
        say = (S("pincode_digits", pincode=given["rejected"]),)
    v = replace(v, draft=_keep_for_later(v, e, acts) | {"address": known})
    missing = tuple(k for k in PARTS if not known.get(k))
    if missing:
        d = _ask(v, "COLLECTING", Question("address", missing=missing), *say)
        return replace(d, unsure_count=int(unclear), taken="asked_again") if say or unclear else d
    return _d(v, "COLLECTING", question=v.question, action=CheckPincode(known["pincode"]))


def _asks_address(v: View) -> bool:
    return v.question is not None and v.question.kind == "address"


def _part_unknown(v: View) -> Decision:
    """ "There is no landmark": say why we ask, once. The second time a person has to look."""
    if v.unsure_count:
        return _give_up(v, v.question)
    help_ = (S("landmark_help"),) if "landmark" in v.question.missing else ()
    d = _ask(v, _stay(v), v.question, S("address_needed"), *help_)
    return replace(d, unsure_count=1, taken="asked_again")


def _pincode(v: View, result: PincodeResult | None) -> Decision:
    known = v.draft["address"]
    if result and result.valid and result.serviceable:
        return _propose(v, "address", {k: known[k] for k in PARTS})
    if result is None:  # keep it, and try once more when the customer writes again
        d = _ask_pincode_again(v, S("pincode_unchecked"))
        return replace(d, draft=d.draft | {"unchecked": known["pincode"]})
    problem = S("pincode_not_served" if result.valid else "pincode_unknown", pincode=known["pincode"])
    return _ask_pincode_again(v, problem)


def _ask_pincode_again(v: View, problem: Say) -> Decision:
    v = replace(v, draft=v.draft | {"address": _without(v.draft.get("address", {}), "pincode")})
    missing = tuple(k for k in PARTS if not v.draft["address"].get(k))
    return replace(_ask(v, "COLLECTING", Question("address", missing=missing), problem), taken="asked_again")


def _pay(v: View, e: Heard, acts: list[str]) -> Decision:
    if not _can_pay(v):
        already = S("status_link", link=v.link) if v.link_sent else S("no_cash_due")
        if v.phase == "AWAITING_CONFIRMATION":
            return _repeat(v, already)
        return _offer(v, already, phase=_stay(v))
    if _reads_back(v, "address"):
        return _finish_this_first(v, e, acts)
    return _propose(replace(v, draft=_keep_for_later(v, e, acts)), "payment_mode", {"mode": "prepaid"})


def _refuse(v: View, e: Heard, acts: list[str]) -> Decision:
    if v.costly:  # nothing brings a parcel back later
        return _d(v, "NEEDS_DESK", S("desk_return"), desk="costly_return", taken="handed_over")
    reason = "not_ordered" if e.not_ordered or v.draft.get("not_ordered") else "customer_refused"
    return _propose(v, "rto", {"reason": reason})


def _can_pay(v: View) -> bool:
    return v.cod and not v.link_sent and "payment_mode" in v.allowed


def _keep_for_later(v: View, e: Heard, acts: list[str]) -> dict:
    """Several requests: one is handled now. A slot and an online payment are saved for after it, also when
    their read-back was open and the customer moved on to something that has to come first."""
    draft, waiting = dict(v.draft), v.proposal if v.phase == "AWAITING_CONFIRMATION" else None
    if "request_slot" in acts:
        day, slot, _ = _day_and_slot(replace(v, question=None), e)
        draft |= {"date": day.isoformat() if day else None, "slot": slot}
    elif waiting and waiting["op"] == "reattempt":
        draft |= waiting["payload"]
    paying_later = "pay_online" in acts and _reads_back(v, "address") or "pay_online" in acts[1:]
    if (paying_later or _reads_back(v, "payment_mode") and acts[0] == "fix_address") and _can_pay(v):
        draft["also"] = "pay_online"
    return draft


# ---- Asking and reading back
def _propose(v: View, op: str, payload: dict, *say: Say) -> Decision:
    q, read_back = _read_back(v, op, payload)
    draft = _without(v.draft, "offer") | ({"return_shown": True} if op == "rto" else {})
    return Decision(
        "AWAITING_CONFIRMATION", (*say, read_back), q, (op, payload), draft=draft, taken="read_back"
    )


def _read_back(v: View, op: str, payload: dict) -> tuple[Question, Say]:
    if op == "reattempt":
        day, slot = date.fromisoformat(payload["date"]), payload["slot"]
        return Question("confirm", date=day, slot=slot), S("readback_slot", when=(day, slot))
    if op == "address":
        return Question("confirm"), S("readback_address", **payload)
    if op == "payment_mode":
        return Question("confirm"), S("readback_payment")
    return Question("confirm"), S(
        "readback_return_again" if v.draft.get("return_shown") else "readback_return"
    )


def _offer(v: View, *say: Say, exclude: tuple = (), phase: str = "COLLECTING") -> Decision:
    if "reattempt" not in v.allowed:
        return _ask(v, phase, _menu(v), *say)
    return _ask(v, phase, questions.offer(v.now, v.starts, exclude), *say)


def _ask(v: View, phase: str, q: Question, *say: Say) -> Decision:
    return _d(v, phase, *say, _question_line(q), question=q)


def _question_line(q: Question) -> Say:
    if q.kind == "slot":
        return S("ask_time", day=q.date)
    if q.kind == "day":
        return S("ask_day", slot=q.slot) if q.slot else S("ask_which_day")
    if q.kind == "address":
        return S("ask_address", missing=q.missing)
    acts = {o.act for o in q.options} - {"ask_human"}
    if acts == {"request_slot"}:
        return S("ask_slot")
    if acts == {"request_slot", "pay_online"}:
        return S("ask_pay_or_slot")
    if acts == {"request_slot", "refuse_delivery"}:
        return S("ask_slot_or_return" if _has_slots(q) else "ask_want_or_return")
    return S("ask_menu")


def _repeat(v: View, *say: Say) -> Decision:
    """The open question once more, or a menu if there is none. A read-back whose slot has passed is dropped."""
    q, phase = v.question, _stay(v)
    if q and q.kind == "confirm":
        p = v.proposal
        if p and p["id"] == q.proposal_id and not (p["op"] == "reattempt" and _slot_problem(v, p["payload"])):
            return _d(v, phase, *say, _read_back(v, p["op"], p["payload"])[1], question=q)
        phase = "COLLECTING" if phase == "AWAITING_CONFIRMATION" else phase
        return _offer(v, *say, phase=phase)
    if phase == "AWAITING_CONFIRMATION":
        phase = "COLLECTING"
    return _ask(v, phase, questions.refresh(q, v.now, v.starts) if q else _menu(v), *say)


def _menu(v: View) -> Question:
    pay = (QuestionOption("pay_online"),) if _can_pay(v) else ()
    rest = (QuestionOption("fix_address"), *pay, QuestionOption("refuse_delivery"))
    return Question("choice", _allowed(v, (*questions.slots(v.now, v.starts), *rest)))


def _allowed(v: View, options: tuple[QuestionOption, ...]) -> tuple[QuestionOption, ...]:
    return tuple(o for o in options if ACT_TO_OP[o.act] in v.allowed) or (PERSON,)


def _unclear(v: View, r: Reading | None = None) -> Decision:
    """Nothing to act on. A numbered question the first time, the same with "Talk to a person" the second time in a row,
    and the desk the third time. A script we cannot read goes there at once."""
    if r and r["why"] == "unreadable":
        return _give_up(v, None, S("desk_human"))
    if v.unsure_count >= GIVE_UP - 1:
        return _give_up(v, _repeat(v).question)
    d = replace(_asked_again(v, r), unsure_count=v.unsure_count + 1, taken="asked_again")
    return replace(d, question=_with_person(d.question)) if v.unsure_count else d


def _asked_again(v: View, r: Reading | None) -> Decision:
    d = _repeat(v, S("not_understood"))
    q = d.question
    if r and r["why"] == "bad_option_number" and q.kind == "choice":
        say = (S("bad_number", count=len(q.options)), *d.say[1:])
        return replace(d, say=say)
    if q.kind == "confirm" and not v.ask_only:  # no number for yes: "1" could be meant for an older menu
        return d
    if q.kind == "address" and v.draft.get("address"):  # half an address is worth more than a menu
        return d
    if q.kind in ("slot", "day", "address"):
        d = _ask(v, d.phase, _menu(v), S("not_understood"))
        q = d.question
    maybe = [QuestionOption(a) for a in (r["maybe"] if r else ()) if _can_offer(v, a)]
    maybe = [o for o in maybe if o.act not in {x.act for x in q.options}]
    options = (*(q.options or (YES_NO if q.kind == "confirm" else ())), *maybe)[:9]
    return replace(d, question=replace(q, options=options))


def _can_offer(v: View, act: str) -> bool:
    if act == "pay_online":
        return _can_pay(v)
    return act == "ask_human" or act in REQUESTS and ACT_TO_OP[act] in v.allowed


def _with_numbers(v: View, d: Decision, by_customer: bool) -> Decision:
    """READER_MODE=ask_only: only a picked number is acted on, so an address needs a person."""
    if d.question.kind != "address":
        return replace(d, question=questions.numbers_only(d.question, v.now, v.starts))
    if by_customer:
        return _d(v, "NEEDS_DESK", S("desk_human"), desk="asked_human", taken="handed_over")
    return replace(d, say=(*d.say[:-1], S("ask_menu")), question=_menu(v))


# ---- The first message
def _opener(v: View) -> Decision:
    if v.recorded or v.draft.get("closed"):
        return _d(v, v.phase, *_recorded(v))
    say = (S("opener"), _reason(v), S("safety"))
    slots = questions.slots(v.now, v.starts)
    if v.reason_code == "ADDRESS_ISSUE" and "address" in v.allowed:
        q = Question("address", missing=PARTS)
    elif v.reason_code == "COD_NOT_READY" and _can_pay(v):
        q = Question("choice", _allowed(v, (QuestionOption("pay_online"), *slots)))
    elif v.reason_code == "CUSTOMER_REFUSED" and {"rto", "reattempt"} <= set(v.allowed):
        q = Question("choice", (ANOTHER_TIME, QuestionOption("refuse_delivery")))
    else:
        return _offer(v, *say, phase="AWAITING_CUSTOMER")
    return _ask(v, "AWAITING_CUSTOMER", q, *say)


def back(v: View) -> Decision:
    """A person gave the chat back. The customer sees where things stand and a fresh list: the old numbers are dead."""
    return _repeat(v, S("status_waiting"))


def in_another_language(v: View) -> Decision | None:
    """The customer chose a language on the page. What is open is asked once more in it. Nothing is open: nothing to say."""
    open_ = v.question is not None and (v.phase in WAITING or v.phase == "NEEDS_DESK" and v.desk_reason in BOT_MAY_RESUME)
    return _repeat(v) if open_ and not v.stuck else None


def remind(v: View) -> Decision:
    """The one reminder: the open question once more."""
    return _repeat(v, S("reminder"))


# ---- After a write. The courier part has already moved the chat to its new state.
def _written(v: View, e: Written) -> Decision:
    r = e.result
    if e.op == "opt_out" or v.phase == "OPTED_OUT":
        return _d(v, v.phase, taken="none")
    if r.state == "succeeded":
        return _done(v, e)
    if r.state == "unknown":
        if r.code == "mismatch" or v.phase == "NEEDS_DESK":
            return _d(v, "NEEDS_DESK", S("desk_unconfirmed"), desk="write_unknown", taken="handed_over")
        return _d(v, "WRITING", S("not_confirmed_yet"))
    if r.code == "OPTED_OUT":
        return _d(v, "OPTED_OUT", opted_out=True, taken="opted_out")
    if r.code in BAD_PIN and e.op == "address":
        v = replace(v, draft=v.draft | {"address": dict(e.payload)})
        return _ask_pincode_again(v, S(BAD_PIN[r.code], pincode=e.payload["pincode"]))
    if r.state == "rejected":
        return _d(v, "NEEDS_DESK", S("desk_rejected"), desk="write_rejected", taken="handed_over")
    return _refused(v, e)


def result_words(op: str, body: dict, link: str | None, cod: bool, booked: bool) -> tuple[Say, ...]:
    """What the bot says once a change is recorded. The desk gets it ready to send for a change of its own."""
    if op == "reattempt":
        when = (date.fromisoformat(body["date"]), body["slot"])
        return S("done_slot", when=when), S("tip_cash" if cod else "tip_phone")
    if op == "rto":
        return (S("done_return"),)
    done = S("done_address") if op == "address" else S("done_payment", link=link)
    return (done,) if booked else (done, S("not_booked_yet"))


def _done(v: View, e: Written) -> Decision:
    said = result_words(e.op, e.payload, e.result.payment_link, v.cod, booked=False)
    if e.op == "reattempt" and v.draft.get("call_first"):
        return Decision("NEEDS_DESK", (*said, S("call_told")), desk="call_first", taken="handed_over")
    if e.op == "reattempt":
        return replace(_d(v, "BOOKED", *said, S("closing")), draft={})
    if e.op == "rto":
        return replace(_d(v, "RETURNING", *said, S("closing")), draft={})
    if e.op == "payment_mode":
        v = replace(v, link_sent=True, link=e.result.payment_link)
    kept = v.draft
    v = replace(v, draft=_without(kept, "date", "slot", "also", "address", "loop") | {"fixed": True})
    if kept.get("also") == "pay_online" and _can_pay(v):
        v = replace(v, draft=v.draft | {k: kept[k] for k in ("date", "slot") if kept.get(k)})
        return _propose(v, "payment_mode", {"mode": "prepaid"}, *said)
    return _slot_step(v, *_kept_slot(kept), None, *said, asking="SLOT_OFFERED")


def _refused(v: View, e: Written) -> Decision:
    """Our own check stopped the write, so nothing was sent."""
    code = e.result.code
    if code in ("cancelled", "taken_over", "not_current"):  # a STOP, a takeover or a newer version does the talking
        return _d(v, v.phase, question=v.question, taken="none")
    if e.op == "reattempt" and code in BAD_SLOT:
        return _offer(v, S(code, **_limit(v)))
    if code in SETTLED_ELSEWHERE and v.recorded:
        return replace(_d(v, v.phase, *_recorded(v)), draft={})
    return _d(v, "NEEDS_DESK", S("desk_rejected"), desk="write_rejected", taken="handed_over")


# ---- Small helpers
def _reason(v: View) -> Say:
    return S(REASONS.get(v.reason_code, "reason_other"))


def _status(v: View, why: bool = False) -> tuple[Say, ...]:
    """Where the parcel is, and why it did not come if they ask."""
    say = (_reason(v),) if why else ()
    if v.link_sent:
        return (*say, S("status_waiting"), S("status_link", link=v.link))
    return (*say, S("status_waiting"), S("status_cash")) if v.cod else (*say, S("status_waiting"))


def _stay(v: View) -> str:
    return "AWAITING_CUSTOMER" if v.phase == "NEW" else v.phase


def _without(d: dict, *keys: str) -> dict:
    return {k: x for k, x in d.items() if k not in keys}


def _d(v: View, phase: str, *say: Say, **kw: Any) -> Decision:
    return Decision(phase, say, **{"draft": v.draft, **kw})
