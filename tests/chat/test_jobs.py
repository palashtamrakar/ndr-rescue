"""The first message, the one reminder, and handing silent chats to the desk."""

from datetime import timedelta

import pytest

from core.types import NotFound, WriteResult


def test_one_reminder_then_the_desk(chat):
    c = chat()
    assert c.wait(minutes=44) == 0 and c.wait(minutes=1) == 1
    text = c.sent()[-1]["body"]
    assert "A reminder" in text and "1. Thursday 24 December, evening" in text and c.row["reminder_sent_at"]
    assert c.wait(minutes=44) == 0 and c.wait(minutes=1) == 1
    assert (c.row["phase"], c.row["desk_reason"], len(c.sent())) == ("NEEDS_DESK", "no_reply", 2)
    assert c.wait(days=5) == 0 and len(c.sent()) == 2 and c.events().count("reminder_sent") == 1


def test_a_late_reply_is_still_welcome(chat):
    c = chat()
    c.wait(minutes=45), c.wait(minutes=45)
    assert c.row["phase"] == "NEEDS_DESK" and c.say("1").phase == "AWAITING_CONFIRMATION"
    assert c.rows("SELECT 1 FROM handoff WHERE conversation_id = %s AND closed_at IS NULL") == []


def test_a_reply_days_later_never_books_a_day_that_has_passed(chat):
    c = chat()
    c.wait(minutes=45), c.wait(minutes=45), c.wait(days=5)
    r = c.say("1")
    assert r.phase == "COLLECTING" and "1. " in r.messages[0].text and "24 December" not in r.messages[0].text


def test_the_reminder_moves_when_the_customer_replies_and_never_comes_twice(chat):
    c = chat()
    c.wait(minutes=30)
    c.say("tomorrow evening")
    assert c.wait(minutes=30) == 0 and c.wait(minutes=15) == 1
    assert "Shall I book it?" in c.sent()[-1]["body"]
    c.say("no")
    n = len(c.sent())
    assert c.wait(minutes=45) == 1 and len(c.sent()) == n and c.row["desk_reason"] == "no_reply"


def test_a_yes_to_the_reminded_read_back_still_counts(chat):
    c = chat()
    c.say("tomorrow evening")
    c.wait(minutes=45)
    assert c.say("yes").phase == "BOOKED"


def test_a_yes_after_the_desk_has_it_writes_nothing(chat):
    c = chat()
    c.say("tomorrow evening")
    c.wait(minutes=45), c.wait(minutes=45)
    assert c.row["phase"] == "NEEDS_DESK"
    r = c.say("yes")  # read back once more
    assert r.action_taken == "read_back" and c.writes() == []
    assert c.say("yes").phase == "BOOKED"


def test_silence_after_a_fix_has_its_own_desk_reason(chat):
    c = chat(reason_code="ADDRESS_ISSUE")
    c.say("14 example street, near water tank, 560038", "yes")
    assert c.wait(minutes=45) == 1 and c.wait(minutes=45) == 1
    assert c.row["desk_reason"] == "fixed_no_slot" and c.writes("reattempt") == []


@pytest.mark.parametrize(
    "ending", [["tomorrow evening", "yes"], ["you are useless idiots"], ["stop"], ["talk to a person"]]
)
def test_no_reminder_once_the_chat_is_over(chat, ending):
    c = chat()
    c.say(*ending)
    n = len(c.sent())
    backup = 1 if ending == ["stop"] else 0  # it makes sure the TMS heard of the STOP, and sends nothing here
    assert c.wait(days=2) == backup and len(c.sent()) == n and len(c.writes("opt_out")) == backup


def test_no_reminder_while_a_write_is_unknown(chat, ctx):
    c = chat()
    ctx.courier.next_results = [WriteResult("unknown")]
    c.say("tomorrow evening", "yes")
    n = len(c.sent())
    assert c.wait(hours=2) == 0 and len(c.sent()) == n


def test_a_reminder_never_offers_a_slot_that_has_passed(chat, ctx):
    ctx.clock.at = ctx.clock.at.replace(hour=16, minute=30)
    c = chat()
    ctx.reader.script["x"] = ctx.reader.read("today evening")
    c.say("x")
    assert "Wednesday 23 December, evening" in c.sent()[-1]["body"]
    c.wait(minutes=45)
    assert "23 December" not in c.sent()[-1]["body"] and c.row["phase"] == "COLLECTING"
    assert c.row["current_proposal_id"] is None


# ---- First contact
def test_a_fresh_first_attempt_is_messaged_without_a_read(chat, ctx):
    c = chat(start=False)
    ctx.courier.down = True
    assert c.wait() == 1 and len(c.sent()) == 1


@pytest.mark.parametrize("kw", [dict(attempt_no=2), dict(hours=30)])
def test_others_are_read_first(chat, ctx, clock, kw):
    hours = kw.pop("hours", 1)
    make = lambda: chat(start=False, attempted_at=clock.now() - timedelta(hours=hours), **kw)
    ctx.courier.down = True
    c = make()
    assert c.wait() == 1 and c.sent() == []
    ctx.courier.down = False
    assert c.wait(seconds=59) == 0 and c.wait(seconds=1) == 1 and len(c.sent()) == 1 and c.row["shipment"]
    out = make()
    ctx.courier.shipments[out.row["awb"]]["opted_out"] = True
    out.wait()
    assert out.sent() == [] and out.row["phase"] == "OPTED_OUT" and ctx.courier.writes == []
    booked = make()
    ctx.courier._apply(booked.row["awb"], "reattempt", {"date": "2026-12-24", "slot": "evening"}, clock.now())
    booked.wait()
    assert booked.sent() == [] and booked.row["phase"] == "BOOKED"


def test_a_shipment_the_tms_does_not_know_goes_to_the_desk(chat, ctx, monkeypatch):
    def gone(*args, **kw):
        raise NotFound("awb")

    monkeypatch.setattr(ctx.courier, "get_shipment", gone)
    c = chat(start=False, attempt_no=2)
    assert c.wait() == 1 and c.sent() == [] and c.wait(days=1) == 0
    assert (c.row["phase"], c.row["desk_reason"]) == ("NEEDS_DESK", "not_found")


def test_a_customer_who_writes_first_is_answered_and_gets_no_opener(chat):
    c = chat(start=False)
    assert c.say("tomorrow evening").phase == "AWAITING_CONFIRMATION"
    assert c.wait() == 0 and len(c.sent()) == 1 and c.row["first_contact_at"]
