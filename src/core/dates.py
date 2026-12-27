"""The only code that turns day words into dates, and the only place the delivery window is checked."""

from datetime import date, datetime, time, timedelta

from core.clock import IST
from core.types import SLOTS

OFFSETS = {"TODAY": 0, "TOMORROW": 1, "DAY_AFTER": 2, "PLUS_3": 3}
WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
WINDOW_DAYS = 3
SLOT_STARTS = {"morning": time(9), "afternoon": time(13), "evening": time(17)}


def resolve(token: str | None, today: date) -> date | None:
    """TOMORROW or FRI to a date. PAST, UNCLEAR, LATER_THAN_WINDOW and None give None."""
    if token in OFFSETS:
        return today + timedelta(days=OFFSETS[token])
    if token in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(token) - today.weekday()) % 7)
    return None


def to_token(day: date, today: date) -> str | None:
    """The word the reader expects for a date. None when the date is outside the window."""
    return {v: k for k, v in OFFSETS.items()}.get((day - today).days)


def check(day: date, slot: str, now: datetime, starts: dict[str, time] = SLOT_STARTS) -> str | None:
    """None if this delivery may be booked, else bad_slot, past, too_late, sunday or slot_started."""
    local = now.astimezone(IST)
    if slot not in SLOTS:
        return "bad_slot"
    if day < local.date():
        return "past"
    if day > local.date() + timedelta(days=WINDOW_DAYS):
        return "too_late"
    if day.weekday() == 6:
        return "sunday"
    if day == local.date() and local.time() >= starts[slot]:
        return "slot_started"
    return None


def next_slots(now: datetime, n: int = 2, starts: dict[str, time] = SLOT_STARTS) -> list[tuple[date, str]]:
    """Up to n legal slots to offer, soonest first. Starts with tomorrow evening, then the next morning."""
    today = now.astimezone(IST).date()
    order = [(1, "evening"), (2, "morning"), (2, "evening"), (3, "morning"), (1, "morning"), (3, "evening")]
    order += [(1, "afternoon"), (2, "afternoon"), (3, "afternoon"), (0, "evening"), (0, "afternoon")]
    legal = [(today + timedelta(days=d), s) for d, s in order]
    legal = [(d, s) for d, s in legal if check(d, s, now, starts) is None][:n]
    return sorted(legal, key=lambda x: (x[0], SLOTS.index(x[1])))


def table(now: datetime, starts: dict[str, time] = SLOT_STARTS) -> list[tuple[date, dict[str, bool]]]:
    """Every day in the window on which something can be booked, and which of its slots can be."""
    today = now.astimezone(IST).date()
    days = [today + timedelta(days=n) for n in range(WINDOW_DAYS + 1)]
    found = [(day, {slot: check(day, slot, now, starts) is None for slot in SLOTS}) for day in days]
    return [(day, slots) for day, slots in found if any(slots.values())]


def quiet_until(now: datetime, hours: tuple[time, time] | None) -> datetime | None:
    """At night the app writes to nobody first. The end of these quiet hours in India, or None if it is not night."""
    if hours is None:
        return None
    local, (begins, ends) = now.astimezone(IST), hours
    at = local.time()
    night = begins <= at or at < ends if begins > ends else begins <= at < ends
    if not night:
        return None
    morning = datetime.combine(local.date(), ends, IST)
    return morning if morning > local else morning + timedelta(days=1)


Hours = tuple[time, time]


def _open_day(day: date, hours: Hours) -> tuple[datetime, datetime]:
    return datetime.combine(day, hours[0], IST), datetime.combine(day, hours[1], IST)


def desk_minutes(start: datetime, end: datetime, hours: Hours) -> float:
    """The minutes between two moments while the desk was open. A night in between does not count."""
    day, last, total = start.astimezone(IST).date(), end.astimezone(IST).date(), timedelta()
    if last - day > timedelta(days=2):  # whole days in between are all the same
        opens, closes = _open_day(day, hours)
        total += (closes - opens) * ((last - day).days - 1)
        days = (day, last)
    else:
        days = tuple(day + timedelta(days=n) for n in range((last - day).days + 1))
    for d in days:
        opens, closes = _open_day(d, hours)
        total += max(timedelta(), min(end, closes) - max(start, opens))
    return total / timedelta(minutes=1)


def desk_minutes_ago(now: datetime, minutes: float, hours: Hours) -> datetime:
    """The moment after which only `minutes` of desk time have passed. What waits since before it waits longer."""
    left, day = timedelta(minutes=minutes), now.astimezone(IST).date()
    while True:
        opens, closes = _open_day(day, hours)
        end = min(now, closes)
        if end - opens >= left:
            return end - left
        left -= max(timedelta(), end - opens)
        day -= timedelta(days=1)


def label_en(day: date, slot: str | None = None) -> str:
    """Thursday 24 December, evening. Other languages belong to the chat templates."""
    return f"{day:%A} {day.day} {day:%B}" + (f", {slot}" if slot else "")
