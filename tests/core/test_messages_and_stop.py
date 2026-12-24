from threading import Barrier, Thread

import pytest

from core import conversations, events, handoffs, jobs, messages
from core.jobs import Runner

ME = "human:Fatima"


def send(ctx, cid, text="hi", **kw):
    with ctx.db.tx() as conn:
        return messages.send(conn, cid, text, ctx.clock.now(), **kw)


def get(ctx, cid):
    with ctx.db.tx() as conn:
        return conversations.get(conn, cid)


def take(ctx, cid, who=ME, epoch=0):
    with ctx.db.tx() as conn:
        return conversations.change_owner(conn, cid, who, epoch, ctx.clock.now())


def stop(ctx, cid):
    with ctx.db.tx() as conn:
        return conversations.request_stop(conn, cid, ctx.clock.now(), 10)


def test_stop_sends_one_message_then_nothing(ctx, make_chat):
    cid = make_chat(ctx)
    first = ctx.chat.opt_out(cid, "customer")
    assert len(first.messages) == 1 and first.phase == "OPTED_OUT"
    assert ctx.chat.opt_out(cid, "customer").messages == []
    assert send(ctx, cid) is None and send(ctx, cid, sender=ME) is None
    assert send(ctx, cid, template_id=messages.STOP_REPLY) is None
    assert ctx.chat.handle_customer_message(cid, "hello?").messages == []
    assert [w[1] for w in ctx.courier.writes] == ["opt_out"]


def test_stop_covers_the_person_live_but_only_the_shipment_in_a_test_hook(ctx, make_chat):
    a, b = make_chat(ctx, phone="0000099999"), make_chat(ctx, phone="0000099999")
    x, y = (make_chat(ctx, mode="eval", phone="0000099999") for _ in range(2))
    ctx.chat.opt_out(x, "customer")
    assert not any(get(ctx, c)["suppressed"] for c in (a, b, y))
    ctx.chat.opt_out(a, "customer")
    assert get(ctx, b)["suppressed"] and not get(ctx, y)["suppressed"]
    assert get(ctx, make_chat(ctx, phone="0000099999"))["phase"] == "OPTED_OUT"  # a later failed delivery too


def test_a_draft_is_dropped_when_the_chat_changes_hands(ctx, make_chat):
    cid = make_chat(ctx)
    epoch = get(ctx, cid)["owner_epoch"]
    assert take(ctx, cid)
    assert send(ctx, cid, expected_epoch=epoch) is None and send(ctx, cid) is None
    assert send(ctx, cid, sender="human:Someone") is None
    assert send(ctx, cid, sender=ME).seq == 1


def test_two_takeovers_one_wins(ctx, make_chat):
    cid, gate, won = make_chat(ctx), Barrier(2), []

    def click(name):
        gate.wait()
        if take(ctx, cid, f"human:{name}"):
            won.append(name)

    threads = [Thread(target=click, args=(n,)) for n in ("A", "B")]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(won) == 1 and get(ctx, cid)["owner"] == f"human:{won[0]}" and get(ctx, cid)["owner_epoch"] == 1


@pytest.mark.usefixtures("overrides_on")
def test_popup_locks_the_chat_and_no_click_opts_out(ctx, make_chat):
    cid, runner = make_chat(ctx), Runner(ctx.db, ctx.clock, ctx.job_handlers())
    runner.run_due()
    take(ctx, cid)
    ctx.chat.handle_customer_message(cid, "stop")
    assert get(ctx, cid)["stop_requested_at"] and send(ctx, cid, sender=ME) is None
    ctx.clock.advance(seconds=9)
    assert runner.run_due() == 0 and not get(ctx, cid)["suppressed"]
    ctx.clock.advance(seconds=1)
    assert runner.run_due() == 1 and get(ctx, cid)["phase"] == "OPTED_OUT"


@pytest.mark.usefixtures("overrides_on")
def test_popup_override_lets_only_that_operator_write(ctx, make_chat):
    cid, runner = make_chat(ctx), Runner(ctx.db, ctx.clock, ctx.job_handlers())
    runner.run_due()
    take(ctx, cid)
    assert stop(ctx, cid)
    assert not ctx.chat.override_stop(cid, "human:Someone") and ctx.chat.override_stop(cid, ME)
    ctx.clock.advance(seconds=60)
    assert runner.run_due() == 0
    assert send(ctx, cid, sender=ME) and send(ctx, cid, template_id=messages.HOLDING) is None
    assert stop(ctx, cid) and send(ctx, cid, sender=ME) is None  # a second STOP opens it again


@pytest.mark.usefixtures("overrides_on")
def test_every_override_is_reported_and_nothing_else_is(ctx, make_chat):
    a, b = make_chat(ctx), make_chat(ctx)
    for cid in (a, b):
        take(ctx, cid)
    for cid in (a, a, b):  # the same chat twice gives two rows
        assert stop(ctx, cid)
        ctx.clock.advance(seconds=4)
        assert ctx.chat.override_stop(cid, ME) and not ctx.chat.override_stop(cid, ME)
    assert stop(ctx, b)
    ctx.chat.opt_out(b, ME)  # opting out is not an override
    with ctx.db.tx() as conn:
        rows = conn.execute("SELECT * FROM stop_override ORDER BY override_at").fetchall()
        assert (
            conn.execute("SELECT count(*) AS n FROM event WHERE kind = 'stop_overridden'").fetchone()["n"]
            == 3
        )
    assert [r["conversation_id"] for r in rows] == [a, a, b] and {r["operator"] for r in rows} == {ME}
    assert all((r["override_at"] - r["stop_at"]).seconds == 4 and r["reviewed_at"] is None for r in rows)


def test_popup_is_not_used_while_the_bot_runs_the_chat(ctx, make_chat):
    assert not stop(ctx, make_chat(ctx))


def test_same_client_id_is_saved_once(ctx, make_chat):
    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        one = messages.save_customer(conn, cid, "hi", ctx.clock.now(), "c1")
        two = messages.save_customer(conn, cid, "hi", ctx.clock.now(), "c1")
    assert one[1] and not two[1] and one[0]["id"] == two[0]["id"]


def test_one_reminder_ever(ctx, make_chat):
    cid, now, ran = make_chat(ctx), ctx.clock.now(), []
    runner = Runner(ctx.db, ctx.clock, {"reminder": lambda job: ran.append(job["id"])})
    with ctx.db.tx() as conn:
        assert jobs.schedule(conn, "reminder", now, cid) and jobs.schedule(conn, "reminder", now, cid)
        assert jobs.cancel(conn, cid, ("reminder",)) == 1
        assert jobs.schedule(conn, "reminder", now, cid)
    assert runner.run_due() == 1
    with ctx.db.tx() as conn:
        assert not jobs.schedule(conn, "reminder", now, cid)
    assert runner.run_due() == 0 and len(ran) == 1


def test_handoff_is_open_once_and_stops_reminders(ctx, make_chat):
    cid, now = make_chat(ctx), ctx.clock.now()
    with ctx.db.tx() as conn:
        jobs.schedule(conn, "reminder", now, cid)
        handoffs.open(conn, cid, "unclear", now)
        handoffs.open(conn, cid, "asked_human", now)
        assert conn.execute("SELECT count(*) AS n FROM handoff").fetchone()["n"] == 1
        assert (
            conn.execute("SELECT state FROM job WHERE kind = 'reminder'").fetchone()["state"] == "cancelled"
        )
    assert get(ctx, cid)["desk_reason"] == "asked_human"


def test_protected_fields_and_free_text_are_refused(ctx, make_chat):
    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        with pytest.raises(ValueError):
            conversations.update(conn, cid, suppressed=False)
        with pytest.raises(ValueError):
            events.record(conn, "bot_message", ctx.clock.now(), cid, text="x" * 81)
        with pytest.raises(ValueError):
            events.record(conn, "made_up", ctx.clock.now(), cid)
