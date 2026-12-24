from datetime import date, datetime, timedelta

import pytest

from chat import questions
from chat.questions import to_asked
from core import dates
from core.clock import IST
from core.types import Question, QuestionOption

WED, THU, FRI = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 25)
NOW, STARTS = datetime(2026, 12, 23, 10, 0, tzinfo=IST), dates.SLOT_STARTS
CHOICE = questions.offer(NOW, STARTS)


def test_the_same_question_on_different_days():
    first = lambda today: to_asked(CHOICE, today)["options"][0]
    assert first(WED) == {"act": "request_slot", "day": "TOMORROW", "slot": "evening"}
    assert first(THU) == {"act": "request_slot", "day": "TODAY", "slot": "evening"}
    assert first(FRI) == {
        "act": "request_slot"
    }  # the day has passed. The number still points at the real date


def test_every_kind():
    assert to_asked(None, WED) is None
    assert to_asked(Question("slot", date=THU), WED) == {"kind": "slot", "day": "TOMORROW"}
    assert to_asked(Question("slot", date=THU), FRI) == {"kind": "slot"}
    assert to_asked(Question("day", slot="evening"), WED) == {"kind": "day", "slot": "evening"}
    assert to_asked(Question("day"), WED) == {"kind": "day"}
    assert to_asked(Question("address", missing=("pincode",)), WED) == {
        "kind": "address",
        "missing": ["pincode"],
    }


def test_read_backs():
    q = Question("confirm", date=THU, slot="evening")
    pending = {"act": "request_slot", "day": "TOMORROW", "slot": "evening"}
    assert to_asked(q, WED, "reattempt") == {"kind": "confirm", "pending": pending}
    assert to_asked(q, FRI, "reattempt") is None and to_asked(q, WED) is None
    assert to_asked(Question("confirm"), WED, "rto") == {
        "kind": "confirm",
        "pending": {"act": "refuse_delivery"},
    }
    numbered = Question("confirm", questions.YES_NO)
    assert to_asked(numbered, WED, "rto", "yes")["kind"] == "confirm"
    for text in ("1", " 2. ", "१", "௧"):
        assert to_asked(numbered, WED, "rto", text)["options"] == [{"act": "confirm"}, {"act": "deny"}]


def test_stale_choices_are_replaced_in_place():
    q = Question("choice", (QuestionOption("pay_online"), *CHOICE.options[:2]))
    later = NOW + timedelta(days=2)
    new = questions.refresh(q, later, STARTS)
    assert new.options[0].act == "pay_online" and len(new.options) == 3
    assert all(dates.check(o.date, o.slot, later) is None for o in new.options[1:])
    assert questions.refresh(CHOICE, NOW, STARTS) == CHOICE


def test_asking_for_a_time_or_a_day_lists_only_what_can_be_booked():
    assert [o.slot for o in questions.which_time(WED, NOW, STARTS).options] == ["afternoon", "evening"]
    assert questions.which_time(date(2026, 12, 27), NOW, STARTS) is None
    late = datetime(2026, 12, 25, 18, 0, tzinfo=IST)  # Friday evening: Sunday is in the window
    assert [o.date.day for o in questions.which_day(None, late, STARTS).options] == [26, 28]


@pytest.mark.parametrize(
    "text",
    ["I never ordered this. Cancel it.", "I did not order this", "nobody ordered this", "Maine order hi nahi kiya",
     "ye maine nahi mangwaya", "मैंने ऑर्डर नहीं किया", "यह मैंने नहीं मंगाया", "நான் ஆர்டர் செய்யவில்லை",
     "naan order pannala"],
)  # fmt: skip
def test_not_ordered(text):
    assert questions.says_not_ordered(text)


@pytest.mark.parametrize(
    "text", ["I don't want it now", "changed my mind", "nahi chahiye", "வேண்டாம்", "2", "cancel my order"]
)
def test_other_refusals(text):
    assert not questions.says_not_ordered(text)
