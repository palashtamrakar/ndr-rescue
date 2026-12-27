"""Two wishes that end at the desk after the bot did its part: a call before coming, and the return of a costly parcel.
The real chat part, the real reader and the fake courier."""

from uuid import UUID

import pytest

from core import handoffs


@pytest.fixture
def desk(real_ctx):
    def look(c):
        with real_ctx.db.tx() as conn:
            row = conn.execute("SELECT phase, desk_reason, draft FROM conversation WHERE id = %s", (c.cid,)).fetchone()
            return row["phase"], handoffs.reasons(conn, UUID(c.cid))

    return look


def test_the_wish_first_then_the_booking_then_the_desk(customer, desk):
    c = customer()
    answer = c.say("call me before coming")
    assert "pass on to our team" in answer and "1. " in answer and desk(c)[1] == []
    c.say("friday morning")
    answer = c.say("yes")
    assert "Booked" in answer and "I have told our team" in answer and "cannot promise" in answer
    assert desk(c) == ("NEEDS_DESK", ["call_first"])


@pytest.mark.parametrize(
    "said",
    ["friday morning, and call me before you come", "friday morning. phone me when you reach"],
)
def test_all_in_one_message(customer, desk, said):
    c = customer()
    assert "Friday 25 December, morning" in c.say(said)
    assert "I have told our team" in c.say("yes") and desk(c)[1] == ["call_first"]


def test_a_yes_with_the_wish_books(customer, desk):
    c = customer()
    c.say("friday morning")
    assert "Booked" in c.say("yes but call before coming") and desk(c)[1] == ["call_first"]


def test_after_the_booking_the_bot_still_answers(customer, desk):
    c = customer()
    c.say("friday morning"), c.say("yes")
    assert "I have told our team" in c.say("call karke aana") and desk(c)[1] == ["call_first"]
    assert "Friday 25 December" in c.say("when will it come?")
    assert desk(c) == ("NEEDS_DESK", ["call_first"])
    c.say("make it saturday evening")
    assert desk(c)[1] == ["change_after_booking", "call_first"]


def test_who_asks_for_a_person_too_gets_one(customer, desk):
    c = customer()
    assert "will reply to you here" in c.say("please call me") and desk(c)[1] == ["asked_human"]
    d = customer()
    d.say("I want to talk to a person"), d.say("friday morning, and call me before you come")
    answer = d.say("yes")
    assert "Booked" in answer and "will reply to you here" in answer
    assert desk(d)[1] == ["asked_human", "call_first"]


def test_a_stop_in_the_same_message_counts(customer, desk):
    c = customer()
    c.say("stop messaging me. call me before coming")
    assert desk(c)[0] == "OPTED_OUT" or desk(c)[1] == ["stop_check"]


@pytest.mark.parametrize("amount, reason", [(10_000, ["costly_return"]), (9_999, [])])
def test_a_costly_return_needs_a_person(customer, desk, amount, reason):
    c = customer(amount=amount)
    answer = c.say("I don't want it, return it")
    assert desk(c)[1] == reason and ("has to confirm a return" in answer) is bool(reason)
    c.say("yes")
    assert len(c.wrote()) == (0 if reason else 1)


def test_who_changes_their_mind_is_booked_and_the_case_ends(customer, desk):
    c = customer(amount=48_999)
    c.say("return it")
    assert "Friday 25 December" in c.say("no, bring it friday morning")
    assert "Booked" in c.say("yes") and desk(c) == ("BOOKED", [])
