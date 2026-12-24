from datetime import date, datetime

import pytest

from core import dates
from core.clock import IST

WED = date(2026, 12, 23)


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize(
    ("token", "day"),
    [
        ("TODAY", 23),
        ("TOMORROW", 24),
        ("DAY_AFTER", 25),
        ("PLUS_3", 26),
        ("WED", 23),
        ("FRI", 25),
        ("TUE", 29),
    ],
)
def test_resolve(token, day):
    assert dates.resolve(token, WED) == date(2026, 12, day)


@pytest.mark.parametrize("token", ["PAST", "UNCLEAR", "LATER_THAN_WINDOW", None, "nonsense"])
def test_resolve_gives_nothing_for_vague_words(token):
    assert dates.resolve(token, WED) is None


@pytest.mark.parametrize(
    ("now", "day", "slot", "want"),
    [
        (at(23, 10), 24, "evening", None),
        (at(23, 10), 26, "morning", None),
        (at(23, 10), 27, "morning", "too_late"),
        (at(24, 10), 27, "morning", "sunday"),
        (at(23, 10), 22, "morning", "past"),
        (at(23, 10), 23, "morning", "slot_started"),
        (at(23, 9), 23, "morning", "slot_started"),
        (at(23, 8, 59), 23, "morning", None),
        (at(23, 10), 24, "night", "bad_slot"),
    ],
)
def test_check(now, day, slot, want):
    assert dates.check(date(2026, 12, day), slot, now) == want


def test_today_is_the_indian_date():
    just_after_midnight = datetime(2026, 12, 23, 0, 5, tzinfo=IST)  # still 22 December in UTC
    assert dates.check(date(2026, 12, 22), "evening", just_after_midnight) == "past"
    assert dates.check(date(2026, 12, 26), "evening", just_after_midnight) is None


def test_next_slots_are_always_legal():
    for hour in range(0, 24 * 14):
        now = datetime(2026, 12, 20 + hour // 24 if hour < 24 * 12 else 31, hour % 24, tzinfo=IST)
        slots = dates.next_slots(now, 2)
        assert len(slots) == 2 and len(set(slots)) == 2 and slots == sorted(slots, key=lambda s: s[0])
        assert all(dates.check(d, s, now) is None for d, s in slots)


def test_offer_on_a_wednesday():
    assert dates.next_slots(at(23, 10)) == [(date(2026, 12, 24), "evening"), (date(2026, 12, 25), "morning")]
    assert dates.label_en(date(2026, 12, 24), "evening") == "Thursday 24 December, evening"
    assert (
        dates.to_token(date(2026, 12, 25), WED) == "DAY_AFTER"
        and dates.to_token(date(2026, 12, 29), WED) is None
    )
