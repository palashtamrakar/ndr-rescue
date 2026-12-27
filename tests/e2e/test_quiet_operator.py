"""An operator takes a chat and does nothing. Played with the real bot, whose "our team will reply" is no answer."""

import pytest

from core import calls
from tests.console.conftest import Desk


@pytest.fixture
def fatima(world):
    return Desk(world[1].app, "Fatima", "test-password")


@pytest.fixture
def ravi(world):
    return Desk(world[1].app, "Ravi", "test-password")


def listed(desk, c, **filters) -> dict | None:
    return next((r for r in desk.get("/conversations", **filters).json()["chats"] if r["id"] == str(c.cid)), None)


def test_who_takes_a_chat_and_does_nothing_loses_it(customer, fatima, ravi):
    c = customer()
    assert c.say("I want to talk to someone").startswith("Our team will reply to you here.")
    assert listed(ravi, c)["waits"]  # before anybody has it, too
    c.wait(5)
    group = listed(ravi, c)["group"]
    fatima.take(c.cid)
    assert listed(ravi, c)["group"] == group  # a taken case does not jump over the free ones
    c.wait(13)
    assert c.row["owner"] == "human:Fatima" and listed(ravi, c, who="waits")["waits"]
    c.wait(3)
    assert c.row["owner"] == "bot" and c.row["desk_reason"] == "asked_human"
    assert listed(ravi, c, who="free")["waits"] and not listed(ravi, c)["overdue"]
    c.wait(45)
    assert listed(ravi, c)["overdue"]
    ravi.take(c.cid)
    assert listed(fatima, c)["overdue"]  # to take it is not to answer it
    assert ravi.say(c.cid, "Hello, this is Ravi. How can I help?").status_code == 200
    row = listed(fatima, c)
    assert (row["waits"], row["overdue"]) == (False, False)
    c.wait(120)
    assert c.row["owner"] == "human:Ravi"


def test_an_action_gives_more_time_but_is_no_answer(customer, fatima):
    c = customer()
    c.say("I want to talk to someone")
    fatima.take(c.cid)
    c.wait(12)
    assert fatima.post(f"/conversations/{c.cid}/notes", {"text": "I am asking the courier"}).status_code == 200
    c.wait(12)
    assert c.row["owner"] == "human:Fatima" and listed(fatima, c)["waits"]
    c.wait(5)
    assert c.row["owner"] == "bot"


@pytest.mark.parametrize(
    "says, reason",
    [
        (("please change the driver",) * 3, "unclear"),
        (("the delivery man threatened me",), "serious"),
        (("tomorrow evening", "yes", "no, make it another day"), "change_after_booking"),
    ],
)
def test_every_promise_of_a_person_counts(customer, fatima, says, reason):
    c = customer()
    c.say(*says)
    assert c.row["desk_reason"] == reason and "Our team" in c.heard
    fatima.take(c.cid)
    assert listed(fatima, c)["waits"]
    c.wait(17)
    assert c.row["owner"] == "bot"


def test_a_missed_call_waits_without_a_written_word(customer, fatima):
    c = customer()
    with c.ctx.db.tx() as conn:
        calls.ring(conn, c.cid, "offer", c.ctx.clock.now())
    c.ctx.clock.advance(minutes=1)
    assert c.ctx.chat._watch_call({"conversation_id": c.row["id"]}) is None  # over: nobody answered
    assert c.row["desk_reason"] == "asked_human" and c.row["last_customer_message_at"] is None
    fatima.take(c.cid)
    assert listed(fatima, c)["waits"]
    c.wait(17)
    assert c.row["owner"] == "bot"


def test_a_wish_for_a_person_during_a_booking_still_waits_after_it(customer, fatima):
    c = customer()
    c.say("tomorrow evening")
    c.tms.fail("lose_request", on="write", times=None)
    c.say("yes")
    assert "Our team will reply" in c.say("let me talk to a person")
    c.tms.heal()
    c.wait(3)
    assert c.row["outcome"] == "booked" and c.row["desk_reason"] == "asked_human"
    fatima.take(c.cid)
    assert listed(fatima, c)["waits"]


def test_who_waits_for_nothing_is_left_alone(customer, fatima):
    wish, silent = customer(), customer()
    wish.say("tomorrow evening, but call me before coming", "yes")
    assert wish.row["desk_reason"] == "call_first"
    silent.wait(95)
    assert silent.row["desk_reason"] == "no_reply"
    for c in (wish, silent):
        fatima.take(c.cid)
        assert not listed(fatima, c)["waits"]
    silent.wait(100)
    for c in (wish, silent):
        assert c.row["owner"] == "human:Fatima" and not listed(fatima, c)["overdue"]


def test_a_closed_case_keeps_no_old_promise(customer, fatima):
    c = customer()
    c.say("I want to talk to someone")
    fatima.take(c.cid)
    c.wait(2)
    assert fatima.chat(c.cid, "close", {"happened": "helped"}).status_code == 200
    c.wait(2)
    assert not listed(fatima, c)["waits"]
    assert fatima.chat(c.cid, "reopen", {"reason": "I want to look again"}).status_code == 200
    assert not listed(fatima, c)["waits"]


# ---- the test route
def test_after_a_possible_stop_the_test_route_writes_nothing_either(customer, fatima):
    c = customer()
    assert c.say("podhum") == "" and c.row["desk_reason"] == "stop_check"
    fatima.take(c.cid)
    assert c.say("hello, are you there") == ""
    assert fatima.say(c.cid, "Do you still want our messages?").status_code == 200
    assert "Our team has your message" not in c.say("yes, sorry")  # the bot stays out until the desk hands it back


def test_a_possible_stop_after_the_takeover_silences_it_too(customer, fatima):
    c = customer()
    c.say("I want to talk to someone")
    c.wait(1)
    fatima.take(c.cid)
    assert c.say("no more please") == "" and c.say("hello?") == ""
