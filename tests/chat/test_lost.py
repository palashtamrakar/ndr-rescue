"""The app may stop at any moment. A message that was saved still gets its answer, once, and a STOP is obeyed."""

from datetime import timedelta

import pytest

from chat import reminders, stop
from core.types import WriteResult

THU_EVENING = {"date": "2026-12-24", "slot": "evening"}


class Died(Exception):
    pass


@pytest.fixture
def dies(monkeypatch, ctx):
    """dies(c, "_read", "stop") says "stop", and the app stops before (or `after`) that step of the turn."""

    def run(c, step: str, text: str, after: bool = False, **kw):
        place, name = {"gate": (stop, "gate"), "commit": (ctx.courier, "commit")}.get(step, (ctx.chat, step))
        real = getattr(place, name)

        def boom(*args, **kwargs):
            if after:
                real(*args, **kwargs)
            raise Died

        with monkeypatch.context() as m:
            m.setattr(place, name, boom)
            with pytest.raises(Died):
                c.say(text, **kw)

    return run


def again(c, how: str, text: str) -> None:
    """The page sends the same message again, or nobody does and the job finds it."""
    c.say(text, client_id="same-id") if how == "resend" else c.wait(minutes=3)


HOW = pytest.mark.parametrize("how", ["resend", "job"])


@HOW
@pytest.mark.parametrize("step", ["_read", "gate"])
def test_a_lost_stop_is_obeyed(chat, dies, step, how):
    c = chat()
    dies(c, step, "stop", client_id="same-id")
    again(c, how, "stop")
    assert c.row["suppressed"] and c.row["phase"] == "OPTED_OUT"
    c.wait(hours=3)
    assert len(c.sent("customer")) == 1 and len(c.sent()) == 2  # the opener and one confirmation


@HOW
@pytest.mark.parametrize("step", ["_read", "gate", "_turn", "_run", "apply"])
def test_a_lost_request_is_answered_once(chat, dies, step, how):
    c = chat()
    dies(c, step, "tomorrow evening", client_id="same-id")
    assert len(c.sent()) == 1
    again(c, how, "tomorrow evening")
    assert c.row["phase"] == "AWAITING_CONFIRMATION" and "24 December, evening" in c.sent()[-1]["body"]
    c.wait(minutes=5)
    c.say("tomorrow evening", client_id="same-id")
    assert len(c.sent()) == 2
    c.say("yes")
    assert c.writes() == [("reattempt", THU_EVENING)]


@HOW
@pytest.mark.parametrize("after", [False, True], ids=["before the booking", "after it"])
def test_a_lost_yes_books_once(chat, dies, how, after):
    c = chat()
    c.say("tomorrow evening")
    dies(c, "commit", "yes", after=after, client_id="same-id")
    again(c, how, "yes")
    c.wait(minutes=5)
    c.say("yes", client_id="same-id")
    assert c.writes() == [("reattempt", THU_EVENING)] and c.row["phase"] == "BOOKED"
    assert ["Booked" in m["body"] for m in c.sent()] == [False, False, True]


@HOW
@pytest.mark.parametrize("ask, op, said", [("pay online", "payment_mode", "Payment link sent"),
                                           ("14 example street, near water tank, 560038", "address", "address is updated")])  # fmt: skip
def test_a_change_that_was_saved_is_told(chat, dies, how, ask, op, said):
    c = chat(reason_code="COD_NOT_READY" if op == "payment_mode" else "ADDRESS_ISSUE")
    c.say(ask)
    dies(c, "commit", "yes", after=True, client_id="same-id")
    again(c, how, "yes")
    assert [w[0] for w in c.writes()] == [op] and c.row["phase"] == "SLOT_OFFERED"
    assert len(c.sent()) == 3 and said in c.sent()[-1]["body"]


def test_a_write_that_is_not_known_yet_is_told_once_when_it_is(chat, ctx, dies):
    c = chat()
    c.say("tomorrow evening")
    ctx.courier.next_results = [WriteResult("unknown")]
    dies(c, "commit", "yes", after=True, client_id="same-id")
    write = c.rows("SELECT id FROM tms_write WHERE conversation_id = %s")[0]["id"]
    ctx.courier.settle(write)
    c.wait(minutes=5)
    assert ["Booked" in m["body"] for m in c.sent()] == [False, False, True] and len(c.writes()) == 1


def test_an_answer_that_was_saved_is_not_given_twice(chat, dies):
    c = chat()
    dies(c, "apply", "tomorrow evening", after=True, client_id="same-id")
    c.wait(minutes=5)
    r = c.say("tomorrow evening", client_id="same-id")
    assert len(c.sent()) == 2 and [m.text for m in r.messages] == [c.sent()[-1]["body"]]


def test_two_lost_messages_are_answered_in_order(chat, dies):
    c = chat()
    dies(c, "_read", "tomorrow morning")
    dies(c, "_read", "tomorrow evening")
    c.wait(minutes=3)
    assert ["morning" in m["body"] for m in c.sent()[1:]] == [True, False] and len(c.sent()) == 3


def test_a_lost_message_is_not_answered_after_a_later_one(chat, dies):
    """The customer has moved on. Only a STOP, or maybe one, still counts."""
    c = chat()
    dies(c, "_read", "tomorrow morning")
    c.say("tomorrow evening")
    c.wait(minutes=3)
    assert len(c.sent()) == 2
    c.say("yes")
    assert c.writes() == [("reattempt", THU_EVENING)]


@pytest.mark.parametrize("text", ["stop", "stop it"])
@pytest.mark.parametrize("then", ["another message", "takeover"])
def test_a_lost_stop_counts_whatever_happens_next(chat, dies, text, then):
    c = chat()
    dies(c, "_read", text)
    c.take() if then == "takeover" else c.say("tomorrow evening")
    c.wait(minutes=3)
    assert c.row["suppressed"] if text == "stop" else c.row["stop_check"]


def test_no_job_is_left_after_a_normal_answer(chat):
    c = chat()
    c.say("tomorrow evening", "what?", "yes")
    jobs = c.rows("SELECT state FROM job WHERE conversation_id = %s AND kind = 'finish_message'")
    assert jobs and {j["state"] for j in jobs} == {"cancelled"}


def test_a_chat_without_a_timer_reaches_the_desk(chat, ctx):
    """Its reminder is gone, so nothing would ever happen again. A chat with a timer is left alone."""
    reminders.ensure_scheduled(ctx)
    reminders.ensure_scheduled(ctx)  # two copies of the app start
    lost, fine, owned = chat(), chat(), chat()
    owned.take()
    with ctx.db.tx() as conn:
        conn.execute("DELETE FROM job WHERE conversation_id = ANY(%s)", ([lost.cid, owned.cid],))
        assert len(conn.execute("SELECT 1 FROM job WHERE kind = 'find_lost'").fetchall()) == 1
    lost.wait(minutes=11)
    assert (lost.row["phase"], lost.row["desk_reason"]) == ("NEEDS_DESK", "bot_failed")
    assert fine.row["desk_reason"] is None and owned.row["desk_reason"] is None
    lost.wait(minutes=11)
    assert len(lost.sent()) == 1, "it only tells the desk"


@pytest.mark.parametrize("after", [False, True], ids=["before the booking", "after it"])
def test_a_yes_sent_again_while_the_dead_turn_still_holds_the_chat(chat, ctx, dies, after):
    """After a kill nobody gives the chat back, so the second copy only hears "one moment". The job answers it."""
    c = chat()
    c.say("tomorrow evening")
    dies(c, "commit", "yes", after=after, client_id="same-id")
    held = ctx.clock.now() + timedelta(seconds=40)
    c.rows("UPDATE conversation SET lease_owner = 'dead', lease_until = %s WHERE id = %s RETURNING id", held, c.cid)
    c.say("yes", client_id="same-id")
    c.wait(minutes=5)
    assert c.writes() == [("reattempt", THU_EVENING)] and c.row["phase"] == "BOOKED"
    assert sum("Booked" in m["body"] for m in c.sent()) == 1
