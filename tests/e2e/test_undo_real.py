"""After a manager has taken an opt-out back: the courier keeps its own STOP, and nothing may silence the customer again."""

import pytest

from tests.console.conftest import Desk

ASKED = {"reason": "The customer called and asked for messages", "asked": True}


@pytest.fixture
def boss(world):
    return Desk(world[1].app, "Ritu", "test-manager")


@pytest.fixture
def undone(customer, boss):
    c = customer()
    c.say("STOP")
    assert c.row["suppressed"] and ("CUSTOMER_OPTED_OUT", "") in c.wrote()
    assert boss.post(f"/conversations/{c.cid}/undo-opt-out", ASKED).status_code == 200
    return c


def test_the_courier_still_refuses_and_the_chat_stays_open(undone, boss):
    done = boss.chat(undone.cid, "actions", {"op": "reattempt", "payload": {"date": "2026-12-24", "slot": "evening"},
                                             "agreed": True})  # fmt: skip
    assert done.json()["state"] in ("refused", "rejected") and "takes no change" in done.json()["message"]
    assert not undone.row["suppressed"] and undone.row["phase"] != "WRITING"
    assert boss.say(undone.cid, "We will call the courier for you.").status_code == 200


def test_the_customer_gets_a_person_and_not_the_bot(undone, boss):
    assert boss.chat(undone.cid, "close").status_code == 200
    assert undone.say("tomorrow evening").startswith("Our team will reply to you here.")
    assert (undone.row["phase"], undone.row["desk_reason"]) == ("NEEDS_DESK", "asked_human")
    assert undone.say("hello?") == ""  # once is enough
    undone.wait(200)
    assert not undone.row["suppressed"]


def test_stop_still_stops_at_once(undone, boss):
    boss.chat(undone.cid, "close")
    undone.say("STOP")
    assert undone.row["suppressed"] and undone.row["phase"] == "OPTED_OUT"


def test_a_stop_that_the_courier_never_got_is_not_sent_afterwards(customer, boss, world, real_ctx):
    c = customer()
    world[0].fail("error_before", on="write", times=None)
    c.say("STOP")
    before = c.wrote()
    assert before == []
    world[0].heal()
    boss.post(f"/conversations/{c.cid}/undo-opt-out", ASKED)
    c.wait(130)
    assert c.wrote() == before
    with real_ctx.db.tx() as conn:
        left = conn.execute("SELECT 1 FROM tms_write WHERE op = 'opt_out' AND state IN ('prepared','sending','unknown')")
        assert left.fetchone() is None
