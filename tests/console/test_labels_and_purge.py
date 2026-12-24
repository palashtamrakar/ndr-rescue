from datetime import timedelta
from uuid import UUID

import pytest
from conftest import Desk, nowhere

from console import labels, purge
from core.types import WriteResult


def test_what_gets_checked():
    row = {
        "sample_prob": None,
        "status": "ok",
        "body": "ok",
        "booking": False,
        "rules_act": "x",
        "clf_act": "x",
    }
    chance = lambda booked=0, **kw: labels.chance({**row, **kw}, booked)
    assert chance() == 0.1
    assert chance(status="stop") == chance(status="pause") == chance(body="please STOP it") == 1
    assert chance(booking=True) == 1 and chance(234, booking=True) == 0.2
    assert chance(status="unsure") == chance(rules_act=None) == 0.25
    assert chance(status="pause", sample_prob=0.5) == 0.5


def test_checking_a_reading(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    stop = world.reading(cid, status="pause", acts=[], text="stop it")
    clock.advance(seconds=1)
    slot = world.reading(cid, day="TOMORROW", slot="evening", sample_prob=1.0, text="kal shaam")
    queue = desk.get("/readings").json()
    assert [r["message_id"] for r in queue["readings"]] == [slot, stop] and queue["waiting"] == 2

    right = desk.post(f"/readings/{stop}/label", {"act": "opt_out"})
    wrong = desk.post(
        f"/readings/{slot}/label", {"act": "request_slot", "day": "TOMORROW", "slot": "morning"}
    )
    assert right.json()["right"] is True and wrong.json()["right"] is False
    rows = world.sql("SELECT * FROM message_reading ORDER BY created_at")
    assert [(r["label_act"], r["reader_right"], r["label_by"]) for r in rows] == [
        ("opt_out", 1, "human:Fatima"),
        ("request_slot", 0, "human:Fatima"),
    ]
    assert [r["sample_prob"] for r in rows] == [1.0, 1.0] and all(r["label_at"] for r in rows)
    assert desk.get("/readings").json()["readings"] == []
    assert len(world.sql("SELECT 1 FROM event WHERE kind = 'labelled'")) == 2
    assert desk.view(cid)["messages"][0]["reading"]["right"] == 1
    assert desk.post(f"/readings/{stop}/label", {"act": "dance"}).status_code == 422
    assert desk.post(f"/readings/{nowhere()}/label", {"act": "deny"}).status_code == 404


def test_a_flag_puts_a_message_on_the_list(desk, ctx, make_chat, world, monkeypatch):
    monkeypatch.setattr(labels, "_picked", lambda *_: False)  # nothing is drawn by chance
    cid = make_chat(ctx)
    message = world.reading(cid)
    ctx.chat.start(cid)  # the bot's reply, message 2
    assert desk.get("/readings").json()["waiting"] == 0
    assert desk.post(f"/conversations/{cid}/flag", {"seq": 2}).status_code == 200
    (row,) = desk.get("/readings").json()["readings"]
    assert row["message_id"] == message and row["flagged"] and UUID(row["conversation_id"]) == cid


def counts(world, cid) -> list[int]:
    return [
        world.sql(f"SELECT count(*) AS n FROM {table} WHERE conversation_id = %s", cid)[0]["n"]
        for table in ("message", "event", "tms_write", "proposal", "message_reading")
    ]


@pytest.mark.usefixtures("overrides_on")
def test_old_chats_are_deleted_and_the_report_is_not(desk, boss, ctx, make_chat, world, clock):
    old = make_chat(ctx)
    ctx.chat.start(old)
    world.write(old)
    world.reading(old)
    opted = make_chat(ctx, phone="9000000001")
    ctx.chat.opt_out(opted, "customer")
    stuck = make_chat(ctx)
    world.write(stuck, result=WriteResult("unknown"))
    overridden = make_chat(ctx)
    desk.take(overridden)
    world.stop(overridden)
    assert desk.chat(overridden, "stop-override").status_code == 200
    assert desk.say(overridden, "one").status_code == 200

    clock.advance(days=366)
    recent = make_chat(ctx)
    before = counts(world, overridden)
    assert purge.purge(ctx) == clock.now() + timedelta(days=1)

    left = {r["id"] for r in world.sql("SELECT id FROM conversation")}
    assert left == {stuck, overridden, recent}
    assert counts(world, overridden) == before and counts(world, old) == [0, 0, 0, 0, 0]
    assert len(world.sql("SELECT 1 FROM ndr_event")) == 3
    assert len(world.sql("SELECT 1 FROM stop_override")) == 1
    boss = Desk(boss.web.app, "Ritu", "test-manager")  # a year on, the old login has ended
    assert boss.get("/overrides").json()["overrides"][0]["messages_after"] == 1
    again = make_chat(ctx, phone="9000000001")  # the STOP is still remembered
    assert world.conv(again)["suppressed"]


def test_a_recently_used_chat_is_kept(ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    clock.advance(days=364)
    world.customer(cid, "hello again")
    clock.advance(days=2)
    purge.purge(ctx)
    assert world.conv(cid)


def test_a_wrong_setting_deletes_nothing(make_ctx, make_chat, world, clock):
    ctx = make_ctx(real=("console",), keep_days=0)
    cid = make_chat(ctx)
    clock.advance(days=1000)
    purge.purge(ctx)
    assert world.conv(cid)


def test_the_purge_job_is_scheduled_once_and_runs_daily(app, ctx, world, clock):
    jobs = lambda: world.sql("SELECT state, run_at FROM job WHERE kind = 'purge'")
    assert [j["state"] for j in jobs()] == ["waiting"]  # made when the app started
    clock.advance(seconds=1)
    purge.ensure_scheduled(ctx)
    assert len(jobs()) == 1 and jobs()[0]["run_at"] < clock.now()  # not pushed back by a restart
    assert world.runner.run_due() == 1
    (job,) = jobs()
    assert job["state"] == "waiting" and job["run_at"] == clock.now() + timedelta(days=1)
