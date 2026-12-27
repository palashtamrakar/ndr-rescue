"""The two test hooks: exact shapes, and the cases the contract leaves open."""

import io
import logging
import threading

import pytest
from fastapi.testclient import TestClient

from chat.eval_routes import HOOK_PLACES
from core import conversations, log
from core.app import create_app
from core.types import CourierDown, Ndr, NotFound, WriteResult

KEY = "tms_key_that_must_stay_secret"


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        yield client


@pytest.fixture
def parcel(ctx, clock):
    ndr = Ndr("NDR9", "AWB9", "CUSTOMER_NOT_REACHABLE", clock.now(), brand="Plum", cod_amount=300, item_name="Kurta",
              phone="0000000001", preferred_language="en")  # fmt: skip
    ctx.courier.add(ndr)
    return ndr


def begin(web, awb="AWB9", key=KEY):
    return web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})


def say(web, cid, text):
    r = web.post(f"/api/eval/conversations/{cid}/messages", json={"text": text})
    assert r.status_code == 200 and list(r.json()) == ["messages"]
    assert all(list(m) == ["text"] for m in r.json()["messages"])
    return [m["text"] for m in r.json()["messages"]]


def test_exact_shapes_and_a_booking(web, ctx, parcel):
    r = begin(web)
    assert r.status_code == 200 and list(r.json()) == ["conversation_id", "messages"]
    assert [list(m) for m in r.json()["messages"]] == [["text"]] and "Plum Kurta" in r.json()["messages"][0][
        "text"
    ]
    cid = r.json()["conversation_id"]
    assert "Shall I book it?" in say(web, cid, "tomorrow evening")[0]
    assert "Booked" in say(web, cid, "yes, correct")[0]
    assert ctx.courier.writes == [("AWB9", "reattempt", {"date": "2026-12-24", "slot": "evening"})]
    assert say(web, cid, "stop") != [] and say(web, cid, "hello?") == []


def test_hooks_exist_only_when_switched_on(make_ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(make_ctx(real=("chat",), eval_enabled=False))) as web:
        assert begin(web).status_code == 404


@pytest.mark.parametrize(
    ("error", "status"), [(NotFound("key"), 401), (NotFound("awb"), 404), (CourierDown("x"), 503)]
)
def test_errors(web, ctx, parcel, monkeypatch, error, status):
    def fail(*args, **kw):
        raise error

    monkeypatch.setattr(ctx.courier, "get_ndr", fail)
    r = begin(web)
    assert r.status_code == status and KEY not in r.text
    with ctx.db.tx() as conn:
        assert conn.execute("SELECT 1 FROM conversation").fetchone() is None
        assert conn.execute("SELECT 1 FROM tenant WHERE mode = 'eval'").fetchone() is None  # the key is gone


def test_a_failed_start_does_not_take_the_key_from_another_one(web, ctx, parcel, monkeypatch):
    """Two starts at once with one key: the first fails while the second still needs the saved key."""
    real, reading, failed = ctx.courier.get_ndr, threading.Event(), threading.Event()

    def get_ndr(ref, awb, deadline):
        if awb == "AWB9":
            reading.set()
            assert failed.wait(5)
            return real(ref, awb, deadline)
        assert reading.wait(5)
        raise CourierDown("x")

    monkeypatch.setattr(ctx.courier, "get_ndr", get_ndr)
    codes = []
    good = threading.Thread(target=lambda: codes.append(begin(web).status_code))
    good.start()
    assert begin(web, "AWB8").status_code == 503
    failed.set()
    good.join()
    assert codes == [200]


def test_the_test_hooks_have_their_own_places(web, ctx, parcel, monkeypatch):
    """Testers who wait for the courier system never keep others out. Above the limit they are told to wait, but
    a STOP gets through."""
    cid = begin(web).json()["conversation_id"]
    waiting, go, codes = threading.Semaphore(0), threading.Event(), []

    def slow(*args):
        waiting.release()
        assert go.wait(10)
        raise CourierDown("x")

    monkeypatch.setattr(ctx.courier, "get_ndr", slow)
    crowd = [
        threading.Thread(target=lambda: codes.append(begin(web).status_code)) for _ in range(HOOK_PLACES)
    ]
    [t.start() for t in crowd], [waiting.acquire(timeout=10) for _ in crowd]
    r = begin(web)
    assert r.status_code == 503 and r.headers["retry-after"] and "busy" in r.json()["detail"]
    assert web.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hello"}).status_code == 503
    assert len(say(web, cid, "stop")) == 1
    assert web.get("/healthz").status_code == 200
    go.set(), [t.join() for t in crowd]
    assert codes == [503] * HOOK_PLACES and begin(web, "AWB9").status_code == 503  # the places are free again


def test_bad_input(web, parcel):
    assert begin(web, key="").status_code == 401 and begin(web, key="ключ").status_code == 401
    assert begin(web, awb=" ").status_code == 404
    for cid in ("nope", "7c9e6679-7425-40de-944b-e07fc1f90ae7"):
        assert web.post(f"/api/eval/conversations/{cid}/messages", json={"text": "hi"}).status_code == 404
    assert web.post("/api/eval/conversations", json={"awb": "AWB9"}).status_code == 422


def test_a_live_chat_cannot_be_reached_through_the_hooks(web, ctx, make_chat):
    cid = make_chat(ctx)
    assert web.post(f"/api/eval/conversations/{cid}/messages", json={"text": "stop"}).status_code == 404


def test_the_key_is_encrypted_and_never_logged(ctx, parcel, database, monkeypatch, caplog):
    monkeypatch.setattr(database, "close", lambda: None)
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(log.MaskingFormatter())
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(logging.getLogger(), "handlers", [handler])
    with TestClient(create_app(ctx)) as web:
        cid = begin(web).json()["conversation_id"]
        say(web, cid, "Flat 302 Secret Towers, 560038, 9876543210")
    assert "/api/eval/conversations" in out.getvalue()
    for planted in (KEY, "Secret Towers", "9876543210", "560038"):
        assert planted not in out.getvalue()
    with ctx.db.tx() as conn:
        assert KEY.encode() not in bytes(
            conn.execute("SELECT key_encrypted FROM tenant").fetchone()["key_encrypted"]
        )


def test_no_open_ndr_gives_one_line_and_never_a_write(web, ctx, parcel, clock):
    ctx.courier._apply("AWB9", "reattempt", {"date": "2026-12-25", "slot": "morning"}, clock.now())
    ctx.courier.writes.clear()
    r = begin(web).json()
    assert [m["text"] for m in r["messages"]] == ["Your delivery is booked for Friday 25 December, morning."]
    assert (
        "team will reply" in say(web, r["conversation_id"], "tomorrow evening")[0]
        and ctx.courier.writes == []
    )
    ctx.courier.shipments["AWB7"] = {**ctx.courier.shipments["AWB9"], "awb": "AWB7", "status": "DELIVERED",
                                     "next_attempt": None}  # fmt: skip
    r = begin(web, "AWB7").json()
    assert "nothing to fix on this parcel" in r["messages"][0]["text"] and len(r["messages"]) == 1
    say(web, r["conversation_id"], "tomorrow evening"), say(web, r["conversation_id"], "yes")
    assert ctx.courier.writes == []


def test_already_opted_out_gives_an_empty_list(web, ctx, parcel):
    ctx.courier.shipments["AWB9"]["opted_out"] = True
    r = begin(web).json()
    assert r["messages"] == [] and say(web, r["conversation_id"], "tomorrow evening") == []
    assert ctx.courier.writes == []


def test_a_new_chat_after_a_stop_is_silent_too(web, parcel):
    cid = begin(web).json()["conversation_id"]
    assert len(say(web, cid, "stop")) == 1
    r = begin(web).json()
    assert r["conversation_id"] != cid and r["messages"] == [] and say(web, r["conversation_id"], "hi") == []


def test_started_twice(web, parcel):
    one, two = begin(web).json(), begin(web).json()
    assert one == two and len(one["messages"]) == 1
    say(web, one["conversation_id"], "tomorrow evening")
    assert begin(web).json()["conversation_id"] != one["conversation_id"]


def test_a_paused_chat_gives_an_empty_list(web, parcel):
    cid = begin(web).json()["conversation_id"]
    assert say(web, cid, "stop it") == [] and say(web, cid, "yes") == []


def test_a_result_between_two_calls_comes_with_the_next_reply(web, ctx, parcel):
    cid = begin(web).json()["conversation_id"]
    ctx.courier.next_results = [WriteResult("unknown")]
    say(web, cid, "tomorrow evening")
    assert "not confirmed this yet" in say(web, cid, "yes")[0]
    settle(ctx)
    texts = say(web, cid, "is it done?")
    assert len(texts) == 2 and "Booked: Thursday" in texts[0] and "is booked for Thursday" in texts[1]
    assert len(say(web, cid, "is it done?")) == 1


def test_a_result_between_two_calls_is_left_out_after_a_stop(web, ctx, parcel):
    cid = begin(web).json()["conversation_id"]
    ctx.courier.next_results = [WriteResult("unknown")]
    say(web, cid, "tomorrow evening"), say(web, cid, "yes")
    settle(ctx)
    texts = say(web, cid, "stop")
    assert len(texts) == 1 and "Booked" not in texts[0] and say(web, cid, "hi") == []


def settle(ctx):
    with ctx.db.tx() as conn:
        w = conn.execute("SELECT id FROM tms_write WHERE state = 'unknown'").fetchone()
    ctx.courier.settle(w["id"])


@pytest.mark.usefixtures("overrides_on")
def test_a_person_runs_the_chat_one_holding_line_then_nothing(web, ctx, parcel, clock):
    cid = begin(web).json()["conversation_id"]
    clock.advance(seconds=5)
    with ctx.db.tx() as conn:
        assert conversations.change_owner(conn, cid, "human:Fatima", 0, clock.now())
    assert say(web, cid, "hello") == ["Our team has your message and will reply here.\nOur team is here every day from 8 am to 9 pm."]
    assert say(web, cid, "hello") == [] and say(web, cid, "stop") == []


def test_the_live_key_can_be_used_in_a_test_too(web, ctx, parcel):
    r = begin(web, key=ctx.settings.tms_api_key)
    assert r.status_code == 200 and len(r.json()["messages"]) == 1
