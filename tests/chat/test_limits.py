"""How much one sender may send. Whatever the limit, a STOP always gets through."""

import pytest
from fastapi.testclient import TestClient

from core import app as core_app
from core.app import create_app
from core.types import NotFound


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        yield client


@pytest.fixture(params=["page", "hook"])
def post(request, web, chat):
    """post(text) sends one message, through the customer's page or through the test hook."""
    c = chat(mode="live" if request.param == "page" else "eval")
    page = f"/api/chat/{c.row['public_token']}/messages"
    url = page if request.param == "page" else f"/api/eval/conversations/{c.cid}/messages"
    send = lambda text, **more: web.post(url, json={"text": text, **more})
    send.chat = c
    return send


def test_twenty_messages_a_minute(post, clock):
    assert [post("hello").status_code for _ in range(20)] == [200] * 20
    refused = post("hello")
    assert refused.status_code == 429 and refused.headers["retry-after"] == "60"
    assert len(post.chat.sent("customer")) == 20  # it was not saved, so sending it again later is safe
    clock.advance(seconds=61)
    assert post("hello").status_code == 200


@pytest.mark.parametrize("text", ["stop", "stop it"])  # a clear STOP, and one that a person has to look at
def test_a_stop_gets_through_a_full_chat(post, text):
    for _ in range(20):
        post("hello")
    assert post("hello").status_code == 429 and post(text).status_code == 200
    row = post.chat.row
    assert row["suppressed"] if text == "stop" else row["stop_check"]
    assert [post(text).status_code for _ in range(3)] == [
        429
    ] * 3  # it is known now, so the limit counts again


def test_a_resend_is_not_a_new_message(web, chat):
    c = chat()
    url = f"/api/chat/{c.row['public_token']}/messages"
    send = lambda n: web.post(url, json={"text": "hello", "client_id": f"id-{n}"}).status_code
    assert [send(n) for n in range(20)] == [200] * 20
    assert send(20) == 429 and send(3) == 200


def test_a_message_that_is_too_long(post):
    assert post("a" * 4000).status_code == 200
    n = len(post.chat.sent("customer"))
    assert post("a" * 4001).status_code == 422 and len(post.chat.sent("customer")) == n


@pytest.mark.parametrize("text", ["stop " + "a" * 5000, "a" * 5000 + " stop"], ids=["start", "end"])
def test_a_stop_in_a_message_that_is_too_long(post, ctx, text):
    """It is saved with both its ends, so the person who looks at it can see the STOP."""
    real = ctx.reader.read
    ctx.reader.read = lambda t, *a: real("stop" if t.startswith("stop ") or t.endswith(" stop") else t, *a)
    assert post(text).status_code == 200
    saved = post.chat.sent("customer")[-1]["body"]
    assert "stop" in saved and len(saved) <= 4000


def test_no_request_may_be_huge(web, chat):
    url = f"/api/chat/{chat().row['public_token']}/messages"
    big = b'{"text": "' + b"a" * core_app.BODY_MAX + b'"}'
    json = {"Content-Type": "application/json"}
    assert web.post(url, content=big, headers=json).status_code == 413
    in_pieces = (big[i : i + 1000] for i in range(0, len(big), 1000))  # says no length beforehand
    assert web.post(url, content=in_pieces, headers=json).status_code == 413
    assert web.post(url, json={"text": "त" * 4000}).status_code == 200  # the longest message in any script


def test_the_test_hook_takes_short_names_only(web, ctx, monkeypatch):
    def unknown(*args):
        raise NotFound("awb")

    monkeypatch.setattr(ctx.courier, "get_ndr", unknown)
    begin = lambda awb, key: web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
    assert begin("A" * 65, "key").status_code == 422 and begin("A1", "k" * 513).status_code == 422
    assert begin("A" * 64, "k" * 512).status_code == 404


MILD, FILL = "do not bother me so much", "The gate is next to the big water tank and the guard knows us. "


@pytest.mark.parametrize("where, paused", [("start", True), ("end", True), ("middle", False)])
def test_a_long_message_pauses_for_a_hint_only_at_its_start_or_end(chat, ctx, where, paused):
    """A mere hint in the middle of a long story is not a wish for silence. A person reads it either way."""
    c, body = chat(), FILL * 25
    real = ctx.reader.read
    ctx.reader.read = lambda text, *a: {**real("hello", *a), "stop_hint": MILD in text, "status": "pause" if MILD in text else "ok"}
    r = c.say({"start": MILD + ". " + body, "end": body + MILD, "middle": FILL * 12 + MILD + ". " + FILL * 12}[where])
    assert (r.action_taken == "paused", c.row["phase"]) == (paused, "NEEDS_DESK")
    assert bool(r.messages) is not paused


@pytest.mark.parametrize("where", ["start", "middle", "end"])
def test_a_clear_stop_anywhere_in_a_long_message_pauses(chat, ctx, where):
    c, real = chat(), ctx.reader.read
    ctx.reader.read = lambda text, *a: real("stop" if "STOP NOW" in text else "hello", *a)
    n = {"start": 0, "middle": 12, "end": 24}[where]
    assert c.say(FILL * n + "STOP NOW. " + FILL * (24 - n)).action_taken == "paused"
