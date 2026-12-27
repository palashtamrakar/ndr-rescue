"""A change made by the desk counts for the customer's page and for the bot, like one made by the bot."""

import pytest

from chat import slip
from core import conversations
from tests.console.conftest import Desk

ADDRESS = {"line1": "9 New Road", "landmark": "temple", "pincode": "411001"}


@pytest.fixture
def after(customer, world, real_ctx):
    """after(op, payload) has the desk make one change and close the chat. Returns the customer and their page."""

    def run(op, payload=None, reason="CUSTOMER_NOT_REACHABLE"):
        c, desk = customer(reason=reason), Desk(world[1].app, "Fatima", "test-password")
        desk.take(c.cid)
        r = desk.chat(c.cid, "actions", {"op": op, "payload": payload or {}, "agreed": True})
        assert r.status_code == 200 and r.json()["state"] == "succeeded", r.text
        assert desk.chat(c.cid, "close").status_code == 200
        with real_ctx.db.tx() as conn:
            conv = conversations.get(conn, c.cid)
            page = slip.slip(real_ctx.chat, conn, conv, conversations.ndr_of(conn, c.cid))
        return c, page, desk.view(c.cid)["shipment"]

    return run


def test_online_payment(after):
    c, page, seen = after("payment_mode", {"mode": "prepaid"}, "COD_NOT_READY")
    assert page["due"] is None and seen["payment_mode"] == "PREPAID_PENDING"
    assert "payment link was already sent: https://" in c.say("can I pay online")
    assert len([w for w in c.wrote() if w[0].startswith("PAYMENT")]) == 1


def test_an_address(after):
    c, page, seen = after("address", ADDRESS, "ADDRESS_ISSUE")
    assert {k: seen["address"][k] for k in ADDRESS} == ADDRESS
    with c.ctx.db.tx() as conn:
        saved = conversations.get(conn, c.cid)["shipment"]["address"]
    assert {k: saved[k] for k in ADDRESS} == ADDRESS


def test_a_new_slot(after):
    c, page, _ = after("reattempt", {"date": "2026-12-24", "slot": "evening"})
    assert page["state"]["colour"] == "green" and "Thursday 24 December, evening" in page["state"]["headline"]
    assert "Thursday 24 December, evening" in c.say("when will it come?")


def test_a_return(after):
    c, page, _ = after("rto", {"reason": "customer_refused"})
    assert page["due"] is None and page["state"]["colour"] == "green" and "return" in page["state"]["headline"]
    assert "return" in c.say("when will it come?")
    assert c.row["shipment"]["status"] == "RTO_CONFIRMED"
