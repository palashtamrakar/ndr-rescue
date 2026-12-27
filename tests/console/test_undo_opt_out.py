"""A manager takes back a wrong opt-out, because the customer asked. The reason is kept for good."""

import psycopg
import pytest
from conftest import Desk

from console import purge

WHY = "They called us and said the message was for their son"
ASKED = {"reason": WHY, "asked": True}


@pytest.fixture
def stopped(ctx, make_chat):
    cid = make_chat(ctx)
    ctx.chat.opt_out(cid, "customer")
    return cid


def test_only_a_manager_and_only_with_a_reason(desk, boss, world, stopped):
    path = f"/conversations/{stopped}/undo-opt-out"
    assert desk.post(path, ASKED).status_code == 403
    for body in ({}, {"reason": WHY}, {"reason": "ok", "asked": True}, {"reason": " " * 40, "asked": True}):
        assert boss.post(path, body).status_code == 422
    assert world.conv(stopped)["suppressed"]
    assert boss.post(path, ASKED).status_code == 200
    assert boss.post(path, ASKED).status_code == 409  # there is nothing left to take back


def test_the_manager_gets_the_chat_and_can_write(desk, boss, ctx, world, stopped):
    assert boss.say(stopped, "Hello").status_code == 409
    boss.post(f"/conversations/{stopped}/undo-opt-out", ASKED)
    conv = world.conv(stopped)
    assert (conv["suppressed"], conv["owner"], conv["phase"]) == (False, "human:Ritu", "NEEDS_DESK")
    assert boss.say(stopped, "Hello, this is Ritu. Sorry for the silence.").status_code == 200
    seen = desk.view(stopped)
    assert "opt-out was taken back" in seen["card"]["why"] and "still refuses every change" in seen["card"]["why"]


def test_the_report_keeps_who_when_and_why_without_a_phone_number(boss, stopped):
    boss.post(f"/conversations/{stopped}/undo-opt-out", {**ASKED, "reason": f"{WHY}, 0000012345"})
    (row,) = boss.get("/overrides").json()["undone"]
    assert row["manager"] == "Ritu" and row["reason"] == f"{WHY}, ••••2345" and row["stop_at"] <= row["undone_at"]
    titles = [e["title"] for e in boss.get(f"/conversations/{stopped}/timeline").json()["entries"]]
    assert "Opt-out taken back" in titles


def test_the_bot_never_gets_this_chat_back(boss, ctx, world, stopped):
    boss.post(f"/conversations/{stopped}/undo-opt-out", ASKED)
    no = boss.chat(stopped, "handback")
    assert no.status_code == 409 and "Close the case" in no.json()["detail"]
    assert boss.chat(stopped, "close").status_code == 200


def test_a_new_stop_counts_like_the_first(boss, ctx, make_chat, world, stopped):
    boss.post(f"/conversations/{stopped}/undo-opt-out", ASKED)
    ctx.chat.opt_out(stopped, "customer")
    assert world.conv(stopped)["suppressed"] and boss.say(stopped, "Hello").status_code == 409
    assert not [i for i in boss.get("/metrics").json()["zeros"] if i["value"]]


def test_a_new_parcel_is_handled_as_usual_and_other_chats_stay_silent(boss, ctx, make_chat, world):
    first, second = (make_chat(ctx, phone="0000077777") for _ in range(2))
    ctx.chat.opt_out(first, "customer")
    assert world.conv(second)["suppressed"]
    boss.post(f"/conversations/{first}/undo-opt-out", ASKED)
    assert world.conv(second)["suppressed"] and not world.conv(first)["suppressed"]
    assert world.conv(make_chat(ctx, phone="0000077777"))["phase"] == "NEW"


def test_who_wrote_after_an_opt_out_is_on_the_managers_page(boss, world, stopped, clock):
    assert boss.get("/overrides").json()["wrote_after"] == []
    clock.advance(minutes=3)
    world.customer(stopped, "I did not say stop, call 0000012345")
    (row,) = boss.get("/overrides").json()["wrote_after"]
    assert row["text"] == "I did not say stop, call ••••2345" and row["conversation_id"] == str(stopped)


def test_the_clean_up_keeps_the_report(boss, app, ctx, clock, world, stopped):
    boss.post(f"/conversations/{stopped}/undo-opt-out", ASKED)
    boss.chat(stopped, "close")
    clock.advance(days=800)
    purge.purge(ctx)
    later = Desk(app, "Ritu", "test-manager")  # the first login is long over
    assert len(later.get("/overrides").json()["undone"]) == 1 and world.conv(stopped)


def test_the_database_itself_keeps_the_report(boss, world, stopped):
    boss.post(f"/conversations/{stopped}/undo-opt-out", ASKED)
    for sql in ("UPDATE stop_undo SET manager = 'Nobody'", "DELETE FROM stop_undo", "TRUNCATE stop_undo"):
        with pytest.raises(psycopg.errors.RaiseException, match="never changed"):
            world.sql(sql)


@pytest.mark.parametrize("taken_back, counted", [(True, 0), (False, 1)])
def test_a_new_parcel_after_an_undo_is_no_message_after_a_stop(boss, ctx, make_chat, world, taken_back, counted):
    first = make_chat(ctx)
    world.sql("UPDATE ndr_event SET phone_hash = 'one-person'")
    ctx.chat.opt_out(first, "customer")
    ctx.clock.advance(seconds=1)
    if taken_back:
        assert boss.post(f"/conversations/{first}/undo-opt-out", ASKED).status_code == 200
    second = make_chat(ctx)
    world.sql("UPDATE ndr_event SET phone_hash = 'one-person'")
    ctx.clock.advance(seconds=1)
    with ctx.db.tx() as conn:
        conn.execute(
            "INSERT INTO message (id, conversation_id, seq, sender, body, created_at)"
            " VALUES (gen_random_uuid(), %s, 99, 'bot', 'hello', %s)",
            (second, ctx.clock.now()),
        )
    zeros = {n["key"]: n["value"] for n in boss.get("/metrics").json()["zeros"]}
    assert zeros["after_stop"] == counted
