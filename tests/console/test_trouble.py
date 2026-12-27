"""What the desk is told when the app itself has a problem."""

from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import Desk

from core import conversations, jobs, notes
from core.jobs import Runner


@pytest.fixture
def trouble(app):
    """A new login each time, because a login does not last as long as these tests."""
    return lambda: Desk(app, "Fatima", "test-password").get("/conversations").json()["trouble"]


def test_nothing_wrong_says_nothing(trouble, ctx, make_chat):
    make_chat(ctx)
    assert trouble() == []


def test_a_failed_job_is_shown_for_a_day(trouble, ctx, make_chat, clock):
    cid = make_chat(ctx, awb="AWBFAILED")
    with ctx.db.tx() as conn:
        jobs.schedule(conn, "first_contact", clock.now(), cid)
    runner = Runner(ctx.db, clock, {"first_contact": lambda job: 1 / 0})
    for _ in range(30):
        runner.run_due(), clock.advance(minutes=1)
    (line,) = trouble()
    assert line["chat"] == str(cid) and "AWBFAILED" in line["text"] and "first message" in line["text"]
    clock.advance(days=1)
    assert trouble() == []


def test_a_stop_that_the_courier_system_does_not_have(trouble, ctx, make_chat, clock, world):
    cid = make_chat(ctx, awb="AWBSTOP")
    ctx.courier.down = True
    with ctx.db.tx() as conn:
        conversations.suppress(conn, cid, "customer", clock.now())
        waiting = """INSERT INTO tms_write (id, tenant_ref, conversation_id, awb, op, revision, idem_key, body, state,
            owner_epoch, created_at) SELECT gen_random_uuid(), tenant_ref, id, awb, 'opt_out', 1, gen_random_uuid(), '{}',
            'unknown', 0, %s FROM conversation WHERE id = %s"""
        conn.execute(waiting, (clock.now(), cid))
    clock.advance(hours=23)
    assert trouble() == []
    clock.advance(hours=2)
    (line,) = trouble()
    assert line["chat"] == str(cid) and "AWBSTOP" in line["text"] and "STOP" in line["text"]
    world.sql("UPDATE tms_write SET state = 'succeeded'")
    assert trouble() == []


def test_no_new_deliveries_are_found(trouble, ctx, clock):
    """Only while the app should look for them."""
    with ctx.db.tx() as conn:
        notes.save(conn, "last_poll", "", clock.now())
    clock.advance(minutes=11)
    assert trouble() == []
    ctx.settings = replace(ctx.settings, poll_enabled=True)
    (line,) = trouble()
    assert line["chat"] is None and "10:00" in line["text"]
    with ctx.db.tx() as conn:
        notes.save(conn, "last_poll", "", clock.now() - timedelta(minutes=5))
    assert trouble() == []


def test_the_numbers_page_shows_the_last_look(desk, ctx, clock):
    ctx.settings = replace(ctx.settings, poll_enabled=True)
    with ctx.db.tx() as conn:
        notes.save(conn, "last_poll", "", clock.now())
    clock.advance(minutes=3)
    item = {i["key"]: i for i in desk.get("/metrics").json()["app"]}
    assert item["last_poll"]["display"] == "3 min ago" and item["failed_jobs"]["display"] == "0"
