"""Audio calls, from the console. The customer's side and the timing are in tests/chat/test_calls.py."""

import pytest
from conftest import Desk

from core import conversations

SDP = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"


@pytest.fixture
def ring(ctx, make_chat):
    def make(cid=None):
        cid = cid or make_chat(ctx)
        with ctx.db.tx() as conn:
            return cid, conversations.start_call(conn, cid, SDP, ctx.clock.now())

    return make


def ringing(who):
    return who.get("/conversations").json()["calls"]


def test_the_first_to_answer_gets_the_call_and_the_chat(desk, other, ring, world):
    cid, call = ring()
    shown = ringing(desk)[0]
    assert (shown["id"], shown["name"], shown["kept_for"]) == (str(call), "Test Person", None)
    assert desk.get(f"/calls/{call}").json() == {"offer": SDP, "servers": []}
    path = f"/conversations/{cid}/calls/{call}"
    assert desk.post(f"{path}/answer", {"sdp": SDP}).status_code == 200
    assert other.post(f"{path}/answer", {"sdp": SDP}).status_code == 409
    assert ringing(other) == [] and desk.get(f"/calls/{call}").status_code == 409
    seen = other.view(cid)
    assert seen["chat"]["owner"] == "Fatima" and seen["call"] == {"by": "Fatima"}
    assert desk.post(f"{path}/beat").json() == {"state": "live", "why": None}
    assert other.post(f"{path}/beat").status_code == 404 and other.post(f"{path}/end").status_code == 404
    assert desk.post(f"{path}/end").status_code == 200
    assert desk.post(f"{path}/beat").json() == {"state": "ended", "why": "operator"}
    assert desk.view(cid)["call"] is None
    kinds = [
        e["kind"] for e in world.sql("SELECT kind FROM event WHERE conversation_id = %s ORDER BY id", cid)
    ]
    assert [k for k in kinds if k.startswith("call")] == ["call_started", "call_answered", "call_ended"]


def test_only_the_person_who_has_the_chat_can_answer(desk, other, ring, make_chat, ctx):
    cid = make_chat(ctx)
    desk.take(cid)
    _, call = ring(cid)
    assert ringing(other)[0]["kept_for"] == "Fatima" and ringing(desk)[0]["kept_for"] is None
    refused = other.post(f"/conversations/{cid}/calls/{call}/answer", {"sdp": SDP})
    assert refused.status_code == 409 and "Fatima" in refused.json()["detail"]
    assert desk.post(f"/conversations/{cid}/calls/{call}/answer", {"sdp": SDP}).status_code == 200


@pytest.mark.parametrize("action", ["handback", "close"])
def test_letting_go_of_the_chat_ends_the_call(desk, ring, world, action):
    cid, call = ring()
    desk.post(f"/conversations/{cid}/calls/{call}/answer", {"sdp": SDP})
    assert desk.chat(cid, action).status_code == 200
    assert world.sql("SELECT ended_why FROM voice_call")[0]["ended_why"] == "handover"


def test_opt_out_ends_the_call(desk, ring, world):
    cid, call = ring()
    desk.post(f"/conversations/{cid}/calls/{call}/answer", {"sdp": SDP})
    desk.post(f"/conversations/{cid}/opt-out")
    assert world.sql("SELECT ended_why, offer, answer FROM voice_call")[0] == {
        "ended_why": "stop",
        "offer": None,
        "answer": None,
    }


def test_bad_calls_and_no_login(desk, app, ring):
    cid, call = ring()
    assert Desk(app, "", "").get(f"/calls/{call}").status_code == 401
    assert desk.post(f"/conversations/{cid}/calls/{call}/answer", {"sdp": "hello"}).status_code == 422
    assert desk.post(f"/conversations/{call}/calls/{call}/answer", {"sdp": SDP}).status_code == 404
    assert desk.get(f"/calls/{cid}").status_code == 409


def test_a_page_that_closed_while_ringing_leaves_the_panel(desk, ring, clock):
    ring()
    clock.advance(seconds=21)
    assert ringing(desk) == []


def test_the_page_may_use_the_microphone_and_nothing_else(desk):
    page = desk.web.get("/ops")
    assert page.headers["permissions-policy"] == "microphone=(self), camera=(), geolocation=()"
    assert desk.web.get("/call.js").status_code == 200
