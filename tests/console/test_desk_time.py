"""A night does not count as waiting, and an operator who went quiet does not keep a customer."""

import pytest
from conftest import Desk

from console import takeover
from core import calls, conversations, handoffs


def to_desk(ctx, cid, reason="asked_human"):
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, reason, ctx.clock.now())


def row(desk, cid):
    return next(c for c in desk.get("/conversations").json()["chats"] if c["id"] == str(cid))


def test_the_night_does_not_make_a_case_overdue(app, ctx, make_chat, clock):
    clock.advance(hours=10, minutes=30)  # 20:30
    cid = make_chat(ctx)
    to_desk(ctx, cid)
    clock.advance(hours=12)  # 08:30 the next morning
    desk = Desk(app, "Fatima", "test-password")
    clock.advance(minutes=-1)
    assert (row(desk, cid)["overdue"], row(desk, cid)["waited"]) == (False, 59)
    clock.advance(minutes=1)
    assert (row(desk, cid)["overdue"], row(desk, cid)["waited"]) == (True, 60)


def test_numbers_count_desk_time(app, ctx, make_chat, clock):
    clock.advance(hours=10, minutes=30)
    cid = make_chat(ctx)
    to_desk(ctx, cid)
    clock.advance(hours=12, minutes=30)  # 09:00
    desk = Desk(app, "Fatima", "test-password")
    desk.take(cid)
    assert "1 h 30 min" in desk.get("/metrics").text


@pytest.fixture
def waiting(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    to_desk(ctx, cid)
    desk.take(cid)
    world.customer(cid, "hello?")
    return cid


def test_the_chat_is_free_after_15_quiet_minutes(desk, other, ctx, world, clock, waiting):
    clock.advance(minutes=14)
    takeover.free_quiet(ctx)
    assert world.conv(waiting)["owner"] == "human:Fatima"
    clock.advance(minutes=1)
    takeover.free_quiet(ctx)
    conv = world.conv(waiting)
    assert (conv["owner"], conv["phase"], conv["desk_reason"]) == ("bot", "NEEDS_DESK", "asked_human")
    assert [c["id"] for c in other.get("/conversations", who="free").json()["chats"]] == [str(waiting)]
    assert desk.say(waiting, "Hello").status_code == 409
    other.take(waiting)
    assert other.say(waiting, "Hello, this is Ravi.").status_code == 200


@pytest.mark.parametrize("what", ["answered", "nobody waits", "at night", "on a call", "opened again"])
def test_when_it_is_freed_and_when_not(desk, ctx, world, clock, waiting, what):
    if what == "answered":
        clock.advance(minutes=10)
        assert desk.say(waiting, "One moment please.").status_code == 200
        world.customer(waiting, "ok")
        clock.advance(minutes=10)
    elif what == "nobody waits":
        desk.say(waiting, "Is tomorrow evening fine?")
        clock.advance(minutes=300)
    elif what == "at night":
        clock.advance(hours=10, minutes=55)  # 20:55
        desk.say(waiting, "Good night.")
        world.customer(waiting, "wait")
        clock.advance(hours=11)  # 07:55: only 5 minutes of desk time
    elif what == "on a call":
        with ctx.db.tx() as conn:
            calls.ring(conn, waiting, "offer", clock.now())
        clock.advance(minutes=20)
    else:
        clock.advance(minutes=10)
        desk.get(f"/conversations/{waiting}", opened=True)  # looking is not answering
        clock.advance(minutes=10)
    takeover.free_quiet(ctx)
    assert world.conv(waiting)["owner"] == ("bot" if what == "opened again" else "human:Fatima")


def test_a_possible_stop_stays_silent_when_the_chat_is_free_again(desk, ctx, world, clock, waiting):
    with ctx.db.tx() as conn:
        conversations.update(conn, waiting, stop_check=True)
    clock.advance(minutes=20)
    takeover.free_quiet(ctx)
    conv = world.conv(waiting)
    assert conv["owner"] == "bot" and conv["stop_check"]
