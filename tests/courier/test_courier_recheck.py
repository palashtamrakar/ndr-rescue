"""A write left at needs_human: an operator looks it up, and it never blocks the shipment for good."""

import time

import pytest

from core import proposals


def stuck(world, cid, fault="lose_reply"):
    """Ends at needs_human: the write leaves, but no reply and no read comes back for 10 minutes."""
    pid, before = world.propose(cid), world.tms.on_call
    world.tms.fail(fault, times=None)

    def on_call():
        if world.tms.calls("reattempt"):  # reads work until the write has left
            world.tms.fail("error_before", on="shipment", times=1)
        before()

    world.tms.on_call = on_call
    world.commit(pid)
    while world.row("tms_write")["state"] != "needs_human":
        world.run_jobs(minutes=1)
    world.tms.on_call = before
    world.tms.heal()
    w = world.row("tms_write")
    assert (w["state"], w["error_code"]) == ("needs_human", "gave_up")
    return w


def recheck(world, w):
    return world.courier.recheck(w["id"], "human:Fatima", time.monotonic() + 20)


def test_it_is_there_so_it_is_done(world):
    cid, awb = world.chat()
    w = stuck(world, cid)
    world.ctx.clock.advance(minutes=3)
    writes = len([c for c in world.tms.calls() if c["method"] == "POST"])
    assert recheck(world, w).state == "succeeded"
    assert len(world.tms.bookings(awb)) == 1
    assert len([c for c in world.tms.calls() if c["method"] == "POST"]) == writes  # it only looked
    w = world.row("tms_write")
    assert (w["state"], w["proof"], world.row("proposal")["status"]) == (
        "succeeded",
        "read_back",
        "committed",
    )
    assert world.row("conversation")["phase"] == "BOOKED"


def test_it_is_not_there_so_the_shipment_is_free_again(world):
    cid, awb = world.chat()
    w = stuck(world, cid, "lose_request")
    world.ctx.clock.advance(minutes=3)
    got = recheck(world, w)
    assert (got.state, got.code) == ("rejected", "not_done") and world.tms.bookings(awb) == []
    assert world.commit(world.propose(cid)).state == "succeeded"
    assert len(world.tms.bookings(awb)) == 1


def test_it_waits_while_the_last_try_may_still_arrive_and_when_the_tms_is_down(world):
    cid, _ = world.chat()
    w = stuck(world, cid)
    assert recheck(world, w).code == "too_soon"
    world.ctx.clock.advance(minutes=3)
    world.tms.fail("error_before", on="read", times=None)
    assert recheck(world, w).code == "no_read"
    assert world.row("tms_write")["state"] == "needs_human"
    with pytest.raises(proposals.WriteInProgress):
        world.propose(cid)


def test_a_settled_write_is_left_alone(world):
    cid, _ = world.chat()
    world.book(cid)
    assert (
        recheck(world, world.row("tms_write")).state == "succeeded"
        and len(world.rows("event", kind="operator_action")) == 0
    )
