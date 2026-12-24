"""The button for a change the courier never confirmed."""

import pytest

from core.types import WriteResult


@pytest.fixture
def stuck(ctx, make_chat, world, desk):
    cid = make_chat(ctx)
    world.write(cid, result=WriteResult("unknown", "mismatch"))
    desk.take(cid)
    return cid


def test_it_blocks_booking_until_it_is_checked(stuck, desk, other, ctx):
    booking = desk.view(stuck)["booking"]
    assert booking["stuck"] and "never confirmed" in booking["locked"]
    assert not other.view(stuck)["booking"]["stuck"]
    assert other.chat(stuck, "recheck").status_code == 409
    done = desk.chat(stuck, "recheck").json()
    assert done["state"] == "succeeded" and "saved as done" in done["message"]
    booking = desk.view(stuck)["booking"]
    assert not booking["stuck"] and booking["locked"] is None
    assert desk.chat(stuck, "recheck").status_code == 409


def test_a_change_that_never_happened_is_dropped(stuck, desk, ctx):
    ctx.courier.next_results = [WriteResult("rejected", "not_done")]
    done = desk.chat(stuck, "recheck").json()
    assert done["state"] == "refused" and "book again" in done["message"]
    slot = {"date": "2026-12-24", "slot": "evening"}
    assert (
        desk.chat(stuck, "actions", {"op": "reattempt", "payload": slot, "agreed": True}).json()["state"]
        == "succeeded"
    )


def test_the_courier_is_down(stuck, desk, ctx):
    ctx.courier.down = True
    assert desk.chat(stuck, "recheck").json()["state"] == "unknown"
    assert desk.view(stuck)["booking"]["stuck"]
