import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from conftest import Desk, nowhere

from console import labels, purge
from core import conversations
from core.secrets import ensure_tenant
from core.types import ACTS, Ndr, WriteResult


def check(world, message_id):
    world.sql(
        "UPDATE message_reading SET label_at = now(), label_act = 'deny' WHERE message_id = %s", message_id
    )


def many(world, cid, n, **fields):
    """n more messages, all newer than the ones before."""
    row = {"status": "ok", "acts": ["off_topic"], "sample_prob": 1e-9, **fields}
    names, marks = ", ".join(row), ", ".join(["%s"] * len(row))
    world.sql(
        f"""WITH m AS (INSERT INTO message (id, conversation_id, seq, sender, body, created_at)
              SELECT gen_random_uuid(), %s, 1000 + n, 'customer', 'ok', %s FROM generate_series(1, %s) n
              RETURNING id, conversation_id, created_at)
            INSERT INTO message_reading (message_id, conversation_id, created_at, {names})
              SELECT id, conversation_id, created_at, {marks} FROM m""",
        cid, world.ctx.clock.now() + timedelta(seconds=1), n, *row.values(),
    )  # fmt: skip


def test_a_stop_is_never_pushed_off_the_list(desk, ctx, make_chat, world):
    """600 newer messages that nobody has to check do not hide it, and it comes before those drawn by chance."""
    cid = make_chat(ctx)
    stop = world.reading(cid, status="stop", acts=[], text="stop", sample_prob=1.0)
    many(world, cid, 600)
    queue = desk.get("/readings").json()
    assert [r["message_id"] for r in queue["readings"]] == [stop] and queue["waiting"] == 1
    world.sql("UPDATE message_reading SET sample_prob = 0.999999 WHERE status = 'ok'")
    queue = desk.get("/readings").json()
    assert (
        queue["readings"][0]["message_id"] == stop and queue["waiting"] > 590 and len(queue["readings"]) == 20
    )


def test_a_message_without_a_saved_chance_is_checked(desk, ctx, make_chat, world):
    world.reading(make_chat(ctx), sample_prob=None)
    assert desk.get("/readings").json()["waiting"] == 1


def test_the_draw_is_fair_and_does_not_change(desk, ctx, make_chat, world):
    many(world, make_chat(ctx), 2000, sample_prob=0.25)
    first = desk.get("/readings").json()
    assert 400 < first["waiting"] < 600 and desk.get("/readings").json() == first
    check(world, first["readings"][0]["message_id"])
    assert desk.get("/readings").json()["waiting"] == first["waiting"] - 1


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


def test_a_flag_puts_a_message_on_the_list(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    message = world.reading(cid, sample_prob=1e-9)  # not drawn by chance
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


def test_old_keys_of_testers_go_but_never_one_in_use(ctx, world, make_chat, clock):
    with ctx.db.tx() as conn:
        for key, mode, days in (
            ("left over", "eval", 999),
            ("new", "eval", 1),
            ("used", "eval", 999),
            ("ours", "live", 999),
        ):
            ref = ensure_tenant(conn, ctx.box, key, mode)
            conn.execute(
                "UPDATE tenant SET created_at = %s WHERE ref = %s", (clock.now() - timedelta(days=days), ref)
            )
            if key == "used":
                ndr = Ndr("NDRKEY", "AWBKEY", "ADDRESS_ISSUE", clock.now())
                conversations.create_for_ndr(
                    conn, ctx.box, ndr, ref, "eval", "eval", clock.now(), contact=False
                )
    purge.purge(ctx)
    with ctx.db.tx() as conn:
        kept = {ctx.box.decrypt(r["key_encrypted"]) for r in conn.execute("SELECT key_encrypted FROM tenant")}
    assert kept == {"new", "used", "ours"}


def test_the_purge_job_is_scheduled_once_and_runs_daily(app, ctx, world, clock):
    jobs = lambda: world.sql("SELECT state, run_at FROM job WHERE kind = 'purge'")
    assert [j["state"] for j in jobs()] == ["waiting"]  # made when the app started
    clock.advance(seconds=1)
    purge.ensure_scheduled(ctx)
    assert len(jobs()) == 1 and jobs()[0]["run_at"] < clock.now()  # not pushed back by a restart
    assert world.runner.run_due() == 1
    (job,) = jobs()
    assert job["state"] == "waiting" and job["run_at"] == clock.now() + timedelta(days=1)


def test_the_page_has_plain_words_for_every_request_and_day():
    script = (Path(labels.__file__).parent / "web" / "app.js").read_text()
    for name, codes in (("ACT", (*ACTS, "unsure")), ("DAY", labels.DAYS)):
        words = re.search(rf"const {name} = \{{(.*?)\n\}};", script, re.S)[1]
        assert set(re.findall(r"(\w+): '", words)) == set(codes)
