"""The bot's last question. It is saved with real dates, and turned into the reader's `asked` form for today."""

import re
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from core import dates
from core.clock import IST
from core.types import OP_TO_ACT, SLOTS, Asked, Question, QuestionOption

PARTS = ("line1", "landmark", "pincode")
NUMBER = re.compile(r"^\W*\d\W*$")  # \d also matches Hindi and Tamil digits
ANOTHER_TIME = QuestionOption("request_slot")
YES_NO = (QuestionOption("confirm"), QuestionOption("deny"))
Starts = dict[str, time]


def to_asked(q: Question | None, today: date, op: str | None = None, text: str = "") -> Asked | None:
    """`op` is the action waiting for a yes, when the question is a read-back. A day that has passed has no
    word any more, so it is left out: the engine still knows the real date and offers new slots."""
    if q is None:
        return None
    word = lambda d: dates.to_token(d, today) if d else None
    if q.kind == "choice" or _picks(q, text):
        return {"kind": "choice", "options": [_option(o, word(o.date)) for o in q.options]}
    if q.kind == "address":
        return {"kind": "address", "missing": list(q.missing)}
    if q.kind == "confirm":
        if op is None or op == "reattempt" and word(q.date) is None:
            return None
        pending = {"act": OP_TO_ACT[op]}
        return {"kind": "confirm", "pending": pending | _filled(day=word(q.date), slot=q.slot)}
    return {"kind": q.kind} | (_filled(day=word(q.date)) if q.kind == "slot" else _filled(slot=q.slot))


def _picks(q: Question, text: str) -> bool:
    """A number that is in the list we showed. "5" to three times of day is still five o'clock."""
    return bool(NUMBER.match(text)) and 1 <= int(re.sub(r"\D", "", text)) <= len(q.options)


def _option(o: QuestionOption, day: str | None) -> dict:
    return {"act": o.act} | (_filled(day=day, slot=o.slot) if day or not o.date else {})


def _filled(**kw: str | None) -> dict:
    return {k: v for k, v in kw.items() if v}


# ---- Building questions. Every slot offered here is legal now.
def offer(now: datetime, starts: Starts, exclude: tuple = ()) -> Question:
    """Two legal slots, or another time."""
    return Question("choice", (*slots(now, starts, exclude), ANOTHER_TIME))


def slots(now: datetime, starts: Starts, exclude: tuple = (), n: int = 2) -> tuple[QuestionOption, ...]:
    found = [s for s in dates.next_slots(now, n + len(exclude), starts) if s not in exclude]
    return _dated(found[:n])


def which_time(day: date, now: datetime, starts: Starts) -> Question | None:
    """Asks for the time of day. None if no slot is left on that day."""
    left = [s for s in SLOTS if dates.check(day, s, now, starts) is None]
    return Question("slot", _dated((day, s) for s in left), date=day) if left else None


def which_day(slot: str | None, now: datetime, starts: Starts) -> Question:
    """Asks for the day, and for the time too when `slot` is not known."""
    today = now.astimezone(IST).date()
    days = [today + timedelta(days=n) for n in range(dates.WINDOW_DAYS + 1)]
    open_on = [
        d for d in days if any(dates.check(d, s, now, starts) is None for s in ([slot] if slot else SLOTS))
    ]
    return Question("day", _dated((d, slot) for d in open_on), slot=slot)


def _dated(pairs) -> tuple[QuestionOption, ...]:
    return tuple(QuestionOption("request_slot", d, s) for d, s in pairs)


def refresh(q: Question, now: datetime, starts: Starts) -> Question:
    """The same question, with any day or slot that can no longer be booked replaced. Not for read-backs."""
    if q.kind == "slot":
        return which_time(q.date, now, starts) or offer(now, starts)
    if q.kind == "day":
        return which_day(q.slot, now, starts)
    if q.kind != "choice":
        return q
    fixed = lambda o: o.date and o.slot
    good = [o for o in q.options if not fixed(o) or dates.check(o.date, o.slot, now, starts) is None]
    if len(good) == len(q.options):
        return q
    taken = tuple((o.date, o.slot) for o in good if fixed(o))
    spare = iter(slots(now, starts, taken))
    kept = [o if o in good else next(spare, None) for o in q.options]
    return replace(q, options=tuple(o for o in kept if o))


def numbers_only(q: Question, now: datetime, starts: Starts) -> Question:
    """READER_MODE=ask_only: the same question, answered with a number. An address cannot be asked this way."""
    if q.kind == "confirm":
        return q if YES_NO[0] in q.options else replace(q, options=(*YES_NO, *q.options))
    if q.kind == "slot" or q.kind == "day" and q.slot:
        return Question("choice", q.options)
    return Question("choice", slots(now, starts, n=6)) if q.kind == "day" else q


# ---- Why a customer sends a parcel back
NOT_ORDERED = re.compile(
    # "I did not get my order" and "order nahi mila" say that it did not come, not that nobody ordered it
    r"\b(?:never|not|did ?n[o'’]?t|have ?n[o'’]?t|no ?(?:one|body))\b"
    r"(?:\W+(?!(?:receiv|get|got|want|need|cancel|deliver|see|seen|sure|in\b)\w*)\w+){0,3}\W+(?:order(?:ed)?|bought|buy)\b"
    r"|\border\b(?:\W+\w+){0,3}\W+(?:nahi+|nahin|nhi|nai)\b(?!\W+(?:mila|mili|aaya|aya|aayi|pahu\w*|chahiye|chahie|cahiye|diya|deliver\w*|lena))"
    r"|\border\b(?:\W+\w+){0,3}\W+(?:pann?a?la|pannavillai|seiyala|seyyala|seiyavillai|podala|pann?a?(?:ve)? ?ill\w*)\b"
    r"|\b(?:my|en|enga|namma) order ill\w*\b"
    r"|\b(?:nahi+|nahin|nhi)\s+(?:mangaya|mangwaya|order)\b"
    r"|(?:ऑर्डर|आर्डर|order)[^।.!?]{0,25}(?:नहीं|नही)|(?:नहीं|नही)\s+(?:मंगाया|मँगाया|मंगवाया|मँगवाया)"
    r"|(?:ஆர்டர்|order)[^.!?]{0,25}(?:செய்யவில்லை|செய்யவே இல்லை|செய்யல|பண்ணவில்லை|பண்ணவே இல்லை|பண்ணல|போடல)"
    r"|(?:என்|எங்கள்|எங்க|நம்ம) ஆர்டர் (?:இல்லை|இல்ல)(?![\u0b80-\u0bff])",
    re.I,
)


def says_not_ordered(text: str) -> bool:
    return bool(NOT_ORDERED.search(text))
