"""One person, several parcels: a STOP in one chat reaches the others."""

import threading

import pytest

from core import conversations, messages
from core.jobs import Runner

pytestmark = pytest.mark.usefixtures("overrides_on")


ME = "human:Fatima"
SAME = {"phone": "0000000077"}


@pytest.fixture
def two(ctx, make_chat):
    """Two parcels of one person. A person runs the first chat, the bot runs the second."""
    a, b = make_chat(ctx, **SAME), make_chat(ctx, **SAME)
    with ctx.db.tx() as conn:
        assert conversations.change_owner(conn, a, ME, 0, ctx.clock.now())
        conversations.update(conn, b, phase="AWAITING_CUSTOMER")
    return a, b


def send(ctx, cid, sender="bot"):
    with ctx.db.tx() as conn:
        return messages.send(conn, cid, "hello", ctx.clock.now(), sender=sender)


def conv(ctx, cid):
    with ctx.db.tx() as conn:
        return conversations.get(conn, cid)


def request(ctx, cid):
    with ctx.db.tx() as conn:
        assert conversations.request_stop(conn, cid, ctx.clock.now(), 10)


def test_nobody_writes_about_another_parcel_while_the_popup_waits(ctx, two):
    a, b = two
    assert send(ctx, b)
    request(ctx, a)
    assert send(ctx, b) is None


def test_after_an_override_only_people_may_write_and_the_desk_gets_the_other_chat(ctx, two, make_chat):
    a, b = two
    request(ctx, a)
    assert ctx.chat.override_stop(a, ME)
    assert send(ctx, a, ME) and send(ctx, b) is None
    row = conv(ctx, b)
    assert (row["phase"], row["desk_reason"], row["stop_check"]) == ("NEEDS_DESK", "stop_check", True)
    with ctx.db.tx() as conn:
        assert conversations.change_owner(conn, b, "human:Ravi", row["owner_epoch"], ctx.clock.now())
        assert conversations.overridden_by(conn, b) == ME  # so handing it back opts them out
    assert send(ctx, b, "human:Ravi")

    new = make_chat(ctx, **SAME)  # a third parcel fails later: no first message from the bot
    with ctx.db.tx() as conn:
        assert not conn.execute(
            "SELECT 1 FROM job WHERE conversation_id = %s AND state = 'waiting'", (new,)
        ).fetchone()
    assert conv(ctx, new)["phase"] == "NEEDS_DESK" and send(ctx, new) is None


def test_a_settled_chat_is_not_sent_to_the_desk(ctx, two):
    a, b = two
    with ctx.db.tx() as conn:
        conversations.update(conn, b, phase="BOOKED")
    request(ctx, a)
    assert ctx.chat.override_stop(a, ME)
    assert conv(ctx, b)["phase"] == "BOOKED" and send(ctx, b) is None


def test_someone_else_is_not_affected(ctx, two, make_chat):
    other = make_chat(ctx)
    request(ctx, two[0])
    assert send(ctx, other)
    assert ctx.chat.override_stop(two[0], ME) and send(ctx, other)


def test_test_hook_chats_never_reach_each_other(ctx, make_chat):
    a, b = make_chat(ctx, "eval", **SAME), make_chat(ctx, "eval", **SAME)
    with ctx.db.tx() as conn:
        assert conversations.change_owner(conn, a, ME, 0, ctx.clock.now())
    request(ctx, a)
    assert send(ctx, b)
    assert ctx.chat.override_stop(a, ME) and send(ctx, b)


def test_a_stop_reaches_the_tms_for_every_parcel_even_after_a_crash(ctx, two):
    a, b = two
    with ctx.db.tx() as conn:  # the app dies right after this, before it tells the TMS
        assert conversations.suppress(conn, a, "customer", ctx.clock.now())
    runner = Runner(ctx.db, ctx.clock, ctx.job_handlers())
    runner.run_due()
    assert [w[0] for w in ctx.courier.writes] == [conv(ctx, b)["awb"]]
    ctx.clock.advance(minutes=2)
    runner.run_due()
    assert {w[0] for w in ctx.courier.writes} == {conv(ctx, a)["awb"], conv(ctx, b)["awb"]}


@pytest.mark.parametrize("way", ["stop", "override"])
def test_two_stops_at_the_same_moment(make_ctx, make_chat, way):
    """One person, two parcels. Each STOP closes both chats, so both must lock them in the same order."""
    ctx, errors = make_ctx(real=("chat",)), []
    if way == "override":
        with ctx.db.tx() as conn:
            conversations.allow_override(conn, True, "human:Ritu", ctx.clock.now())
    for n in range(20):
        pair = [make_chat(ctx, phone=f"00001{n:05}") for _ in range(2)]
        if way == "override":
            for cid in pair:
                with ctx.db.tx() as conn:
                    conversations.change_owner(conn, cid, ME, 0, ctx.clock.now())
                request(ctx, cid)
        gate = threading.Barrier(2)

        def go(cid, gate=gate):
            gate.wait()
            try:
                if way == "stop":
                    ctx.chat.handle_customer_message(cid, "stop")
                else:
                    ctx.chat.override_stop(cid, ME)
            except Exception as e:
                errors.append(type(e).__name__)

        threads = [threading.Thread(target=go, args=(cid,)) for cid in pair]
        [t.start() for t in threads], [t.join() for t in threads]
        if way == "stop":
            assert all(conv(ctx, cid)["suppressed"] for cid in pair)
    assert errors == []
