"""A job that fails for good does not leave its chat in silence: the desk gets it."""

import pytest

from core import conversations, handoffs, jobs
from core.jobs import MAX_TRIES, Runner


@pytest.fixture
def fail(ctx):
    """fail(cid, kind) lets one job of a chat fail again and again for an hour. Returns the job."""

    def run(cid, kind):
        with ctx.db.tx() as conn:
            jobs.schedule(conn, kind, ctx.clock.now(), cid)
        runner = Runner(ctx.db, ctx.clock, {kind: lambda job: 1 / 0})
        for _ in range(60):
            runner.run_due()
            ctx.clock.advance(minutes=1)
        with ctx.db.tx() as conn:
            return conn.execute(
                "SELECT * FROM job WHERE conversation_id = %s AND kind = %s", (cid, kind)
            ).fetchone()

    return run


def look(ctx, cid):
    with ctx.db.tx() as conn:
        return conversations.get(conn, cid)


@pytest.mark.parametrize("kind", ["first_contact", "finish_message", "reminder", "silent_handoff"])
def test_the_desk_gets_the_chat(ctx, make_chat, fail, kind):
    cid = make_chat(ctx)
    job = fail(cid, kind)
    assert (job["state"], job["tries"]) == ("failed", MAX_TRIES)
    assert (look(ctx, cid)["phase"], look(ctx, cid)["desk_reason"]) == ("NEEDS_DESK", "bot_failed")


def test_a_reason_the_desk_already_has_stays(ctx, make_chat, fail):
    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, "stop_check", ctx.clock.now())
    fail(cid, "finish_message")
    assert look(ctx, cid)["desk_reason"] == "stop_check"


@pytest.mark.parametrize("phase", ["BOOKED", "RETURNING", "CLOSED_POLITELY"])
def test_a_reminder_for_a_settled_chat_is_not_worth_a_person(ctx, make_chat, fail, phase):
    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        conversations.update(conn, cid, phase=phase)
    fail(cid, "silent_handoff")
    assert look(ctx, cid)["phase"] == phase
    fail(cid, "finish_message")  # but the customer wrote something, and nobody answered
    assert look(ctx, cid)["desk_reason"] == "bot_failed"


@pytest.mark.parametrize("kind", ["stop_popup", "opt_out_send", "opt_out_retry"])
def test_a_stop_is_never_given_up(ctx, make_chat, fail, kind):
    assert fail(make_chat(ctx), kind)["state"] == "waiting"
