"""Small things at the desk that went wrong when people pressed, waited or came back at an unlucky moment."""

from dataclasses import replace

import psycopg
import pytest
from conftest import Desk
from fastapi.testclient import TestClient

from console import auth
from core import dates
from core.types import WriteResult


@pytest.mark.parametrize("action", ["close", "handback"])
def test_nothing_ends_on_a_customer_who_has_just_written(desk, ctx, make_chat, world, action):
    cid = make_chat(ctx)
    world.customer(cid, "hello")
    desk.take(cid)
    seen = desk.view(cid)["messages"][-1]["seq"]
    world.customer(cid, "one more thing")
    late = desk.chat(cid, action, {"seen": seen})
    assert late.status_code == 409 and "just written" in late.json()["detail"]
    assert world.conv(cid)["owner"] == "human:Fatima"
    assert desk.chat(cid, action, {"seen": seen + 1}).status_code == 200


def test_the_timeline_names_who_handed_back(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.customer(cid, "hello")
    desk.take(cid)
    desk.chat(cid, "handback")
    assert world.sql("SELECT actor FROM event WHERE kind = 'handed_back'") == [{"actor": "human:Fatima"}]


def test_a_mark_counts_once_and_can_be_taken_back(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.reading(cid)
    seq = desk.view(cid)["messages"][-1]["seq"]
    flag = lambda **body: desk.post(f"/conversations/{cid}/flag", {"seq": seq, **body}).status_code
    assert [flag(), flag(), flag()] == [200] * 3
    assert len(world.sql("SELECT 1 FROM event WHERE kind = 'flagged'")) == 1
    assert desk.view(cid)["messages"][-1]["flagged"] and desk.get("/readings").json()["readings"][0]["flagged"]
    assert flag(wrong=False) == 200 and not desk.view(cid)["messages"][-1]["flagged"]
    assert not any(r["flagged"] for r in desk.get("/readings").json()["readings"])
    assert flag() == 200 and desk.view(cid)["messages"][-1]["flagged"]


@pytest.mark.parametrize("table", ["stop_override", "override_switch"])
def test_the_database_itself_keeps_the_override_report(desk, boss, ctx, make_chat, world, overrides_on, table):
    cid = make_chat(ctx)
    desk.take(cid)
    world.stop(cid)
    assert desk.post(f"/conversations/{cid}/stop-override").status_code == 200
    change = {"stop_override": "operator = 'human:Nobody'", "override_switch": "changed_by = 'human:Nobody'"}[table]
    for sql in (f"UPDATE {table} SET {change}", f"DELETE FROM {table}", f"TRUNCATE {table}"):
        with pytest.raises(psycopg.errors.RaiseException, match="never changed"):
            world.sql(sql)
    row = boss.get("/overrides").json()["overrides"][0]
    assert boss.post(f"/overrides/{row['id']}/seen").status_code == 200
    with pytest.raises(psycopg.errors.RaiseException):  # a review is not taken back
        world.sql("UPDATE stop_override SET reviewed_at = NULL, reviewed_by = NULL")


def test_the_card_knows_a_parcel_that_was_settled_by_phone(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    day = "2026-12-24"
    world.sql(
        "UPDATE conversation SET phase = 'BOOKED', shipment = %s::jsonb WHERE id = %s",
        '{"next_attempt": {"date": "' + day + '", "slot": "evening"}}', cid,
    )  # fmt: skip
    card = desk.view(cid)["card"]
    when = dates.label_en(dates.date.fromisoformat(day), "evening")
    assert any(when in line for line in card["done"])
    assert not any("No new delivery" in line for line in card["not_done"])


def test_refusals_are_words_and_not_codes(desk, ctx, make_chat, world):
    cid = make_chat(ctx, reason_code="GATE_LOCKED")
    world.write(cid, result=WriteResult("rejected", code="BAD_DATE"))
    view = desk.view(cid)
    assert "BAD_DATE" not in str(view["card"]) and "does not deliver on that day" in str(view["card"])
    assert view["shipment"]["failure_reason"] == "Gate locked"


def test_odd_texts_are_cleaned_or_refused(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    epoch = desk.epoch(cid)
    post = lambda raw: desk.web.post(
        f"/ops/api/conversations/{cid}/messages", content=raw, headers={"content-type": "application/json"}
    )
    assert post(f'{{"epoch": {epoch}, "text": "Hel\\u0000lo\\ud83d"}}').status_code == 200
    assert world.sql("SELECT body FROM message WHERE sender = 'human:Fatima'") == [{"body": "Hello"}]
    for raw in ('{"epoch": NaN, "text": "x"}', '{"epoch": 1e999, "text": "x"}', "[" * 20_000, "{"):
        assert 400 <= post(raw).status_code < 500, raw[:20]
    address = {"line1": ["14", "New Road"], "landmark": "temple", "pincode": "411002"}
    odd = desk.chat(cid, "actions", {"op": "address", "payload": address, "agreed": True})
    number = desk.chat(cid, "actions", {"op": "reattempt", "payload": {"date": "20261224", "slot": "evening"}, "agreed": True})
    assert odd.status_code == number.status_code == 422


def test_every_page_is_counted_when_the_desk_is_needed(desk, ctx, make_chat, world):
    for _ in range(53):
        make_chat(ctx)
    world.sql("UPDATE conversation SET phase = 'NEEDS_DESK', desk_reason = 'asked_human'")
    data = desk.get("/conversations").json()
    assert data["need_desk"] == 53 and len(data["chats"]) == 50


def test_messages_that_are_not_shown_are_counted(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    assert desk.view(cid)["chat"]["silent"]
    for n in range(503):
        world.customer(cid, f"message {n}")
    chat = desk.view(cid)["chat"]
    assert chat["older"] == 3 and not chat["silent"]


# ---- logging in and out
def test_a_copied_login_ends_with_the_logout(desk, app):
    token = desk.web.cookies["ops_session"]
    thief = TestClient(app, base_url="http://localhost", cookies={"ops_session": token})
    assert thief.get("/ops/api/conversations").status_code == 200
    second = Desk(app, "Fatima", "test-password")
    from_afar = desk.web.post("/ops/logout", headers={"sec-fetch-site": "cross-site"})
    assert from_afar.status_code == 403 and desk.get("/conversations").status_code == 200
    desk.web.post("/ops/logout")
    assert thief.get("/ops/api/conversations").status_code == 401
    assert second.get("/conversations").status_code == 200  # the same person on another computer goes on


def test_the_login_page_says_what_is_wrong(app):
    web = Desk(app, "", "").web
    wrong = web.post("/ops/login", data={"email": 'asha"a"@dellivery.com', "password": "guess"})
    assert wrong.status_code == 422  # quotes are no part of an address
    wrong = web.post("/ops/login", data={"email": "asha@dellivery.com", "password": "guess"})
    assert 'value="asha@dellivery.com"' in wrong.text and "guess" not in wrong.text
    assert "You were logged out" in web.get("/ops?again=1").text and "logged out" not in web.get("/ops").text
    assert web.get("/ops/login").headers["location"] == "/ops"
    plain = TestClient(app, base_url="http://desk.example")
    assert "https://" in plain.get("/ops").text
    assert "Nobody can log in" not in plain.get("/ops", headers={"x-forwarded-proto": "https"}).text


class Ask:
    def __init__(self, peer: str, host: str = "desk.example", **headers):
        self.client = type("C", (), {"host": peer})
        self.headers = {k.replace("_", "-"): v for k, v in headers.items()}
        self.url = type("U", (), {"hostname": host})


def test_nobody_chooses_their_own_address_or_a_weaker_cookie():
    assert auth.client_of(Ask("10.0.0.7", x_forwarded_for="1.1.1.1, 9.9.9.9")) == "9.9.9.9"
    assert auth.client_of(Ask("9.9.9.9", x_forwarded_for="1.1.1.1")) == "9.9.9.9"
    assert not auth.is_local(Ask("10.0.0.7", host="localhost"))
    assert auth.is_local(Ask("127.0.0.1", host="localhost"))


def test_one_person_has_one_name(app, desk, ctx, make_chat):
    cid = make_chat(ctx)
    desk.take(cid)
    again = type(desk)(app, "fatima", "test-password")
    assert again.say(cid, "I am still here").status_code == 200


def test_the_timeline_says_that_the_brand_does_not_allow_a_change(desk, ctx, make_chat, monkeypatch):
    def booked(cid) -> str:
        body = {"op": "reattempt", "payload": {"date": "2026-12-24", "slot": "evening"}, "agreed": True}
        desk.take(cid)
        assert desk.chat(cid, "actions", body).json()["state"] == "succeeded"
        entries = desk.get(f"/conversations/{cid}/timeline").json()["entries"]
        return next(e["detail"] for e in entries if "action book" in (e.get("detail") or ""))

    assert "brand" not in booked(make_chat(ctx))
    real = ctx.brands.get
    monkeypatch.setattr(ctx.brands, "get", lambda brand: replace(real(brand), allowed_actions=("address",)))
    assert "brand_rule does not allow this" in booked(make_chat(ctx))


def test_a_message_to_the_same_person_in_another_chat_is_counted(desk, ctx, make_chat, world):
    first, second = make_chat(ctx), make_chat(ctx)
    world.sql("UPDATE ndr_event SET phone_hash = 'one-person'")
    ctx.chat.opt_out(first, "customer")
    world.sql("UPDATE conversation SET suppressed = false WHERE id = %s", second)
    ctx.clock.advance(seconds=1)
    with ctx.db.tx() as conn:
        now = ctx.clock.now()
        conn.execute(
            "INSERT INTO message (id, conversation_id, seq, sender, body, created_at)"
            " VALUES (gen_random_uuid(), %s, 99, 'bot', 'hello', %s)",
            (second, now),
        )
    zeros = {n["key"]: n["value"] for n in desk.get("/metrics").json()["zeros"]}
    assert zeros["after_stop"] == 1


def test_a_second_stop_does_not_go_under_in_an_override(desk, ctx, make_chat, world, overrides_on):
    cid = make_chat(ctx)
    desk.take(cid)
    world.stop(cid)
    seen = desk.view(cid)["messages"][-1]["seq"]
    ctx.chat.handle_customer_message(cid, "stop")
    late = desk.post(f"/conversations/{cid}/stop-override", {"seen": seen})
    assert late.status_code == 409 and "just written" in late.json()["detail"]
    assert world.conv(cid)["stop_requested_at"]
    assert desk.post(f"/conversations/{cid}/stop-override", {"seen": seen + 1}).status_code == 200
