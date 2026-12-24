"""All four real parts together, through the test hooks and the ops console. Only the courier system is fake."""

import pytest
from fastapi.testclient import TestClient

import courier
from core import app as core_app
from core.db import Database
from core.settings import PARTS
from tools.fake_tms import FakeTms

KEY = "test-tms-key"


@pytest.fixture
def world(make_ctx, clock, monkeypatch):
    monkeypatch.setattr(Database, "open", lambda self: None)  # the test run opened it, and still needs it
    monkeypatch.setattr(Database, "close", lambda self: None)
    ctx = make_ctx(real=PARTS)
    tms = FakeTms(now=clock.now, sleep=clock.sleep)
    ctx.courier = courier.build(ctx, transport=tms.transport())
    with TestClient(core_app.create_app(ctx), base_url="http://localhost") as web:
        yield tms, web


def talk(world, awb, *said, **fields):
    """Plays the customer. Returns the chat's id and everything the bot wrote."""
    tms, web = world
    tms.add(awb, **fields)
    r = web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": KEY})
    assert r.status_code == 200, r.text
    cid, out = r.json()["conversation_id"], [m["text"] for m in r.json()["messages"]]
    for text in said:
        r = web.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
        assert r.status_code == 200, r.text
        out += [m["text"] for m in r.json()["messages"]]
    return cid, out


def wrote(world, awb):
    return [e["event"] for e in world[0].timeline(awb)][1:]


@pytest.mark.parametrize(
    "said,slot",
    [
        (["kal shaam ko bhej do", "haan sahi hai"], "2026-12-24 evening"),
        (["kal shaam", "haan", "thanks"], "2026-12-24 evening"),
        (["tomorrow evening please", "yes but morning", "yes"], "2026-12-24 morning"),
        (["நாளை மாலை வாருங்கள்", "ஆம்", "நன்றி"], "2026-12-24 evening"),
    ],
)
def test_a_booking(world, said, slot):
    talk(world, "A1", *said)
    assert world[0].bookings("A1") == [slot]


def test_an_address_then_a_slot(world):
    home = "Flat 12, Lotus Residency, near water tank, 411045"
    talk(world, "A2", home, "yes", "tomorrow evening", "yes", reason_code="ADDRESS_ISSUE")
    assert wrote(world, "A2") == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]


def test_a_stop_is_confirmed_once_and_then_nothing_is_sent(world):
    _, out = talk(world, "A3", "STOP", "hello?", "tomorrow evening")
    assert wrote(world, "A3") == ["CUSTOMER_OPTED_OUT"] and len(out) == 2  # the opener and one confirmation


def test_a_return(world):
    talk(world, "A4", "I never ordered this, send it back", "yes", reason_code="CUSTOMER_REFUSED")
    assert wrote(world, "A4") == ["RTO_CONFIRMED"]


@pytest.mark.parametrize(
    "kind,times", [("lose_reply", 1), ("lose_reply", 9), ("error_before", 1), ("error_after", 1)]
)
def test_a_lost_answer_never_books_twice(world, kind, times):
    world[0].fail(kind, times=times)
    talk(world, "A5", "tomorrow evening", "yes")
    assert len(world[0].bookings("A5")) == 1


def test_the_console_shows_our_entries_and_the_couriers(world):
    cid, _ = talk(world, "A6", "tomorrow evening", "yes")
    _, web = world
    login = web.post(
        "/ops/login",
        data={"name": "Fatima", "password": "test-password"},
        headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert login.status_code == 303
    kinds = [e["kind"] for e in web.get(f"/ops/api/conversations/{cid}/timeline").json()["entries"]]
    assert "write_result" in kinds and "REATTEMPT_SCHEDULED" in kinds
