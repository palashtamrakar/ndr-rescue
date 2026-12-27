"""Each metric against a small example counted by hand."""

from datetime import timedelta

import pytest

from core import events, handoffs


def numbers(desk) -> dict:
    response = desk.get("/metrics")
    assert response.status_code == 200
    data = response.json()
    items = [*data["outcomes"], *data["costs"], *data["reader"], *data["zeros"]]
    assert all(item["definition"] for item in items)
    return {**{item["key"]: item for item in items}, "by_reason": data["handoffs_by_reason"]}


def test_outcomes_and_cost_by_hand(desk, ctx, make_chat, world, clock):
    """Five eligible NDRs. A and F are booked, B is a confirmed return, C has only a new address, D was never
    contacted. E had opted out first, and T is a test chat, so neither counts."""
    start = clock.now()
    a = make_chat(ctx, attempted_at=start - timedelta(days=2))  # waiting before we started
    ctx.chat.start(a)

    clock.advance(hours=1)
    world.write(a)  # booked 2 days 1 hour after the failed attempt = 2940 minutes
    b = make_chat(ctx)  # failed 5 minutes ago
    ctx.chat.start(b)  # contacted 5 minutes after the attempt
    c = make_chat(ctx, attempted_at=start + timedelta(minutes=30))
    make_chat(ctx, attempted_at=start + timedelta(minutes=40))  # D
    f = make_chat(ctx, attempted_at=start + timedelta(minutes=50))
    ctx.chat.start(f)  # contacted after 10 minutes
    e = make_chat(ctx)
    ctx.chat.opt_out(e, "customer")
    t = make_chat(ctx, mode="eval")
    ctx.chat.start(t)
    world.write(t)

    clock.advance(minutes=30)
    ctx.chat.start(c)  # contacted 60 minutes after the attempt

    clock.advance(minutes=30)
    world.write(f)  # booked 70 minutes after the attempt
    world.write(c, "address")
    with ctx.db.tx() as conn:
        handoffs.open(conn, c, "fixed_no_slot", clock.now())
        handoffs.take(conn, c, "human:Fatima", clock.now())
        handoffs.open(conn, t, "unclear", clock.now())
    clock.advance(minutes=8)
    with ctx.db.tx() as conn:
        events.record(conn, "operator_message", clock.now(), c, actor="human:Fatima")
        handoffs.close(conn, c, clock.now())  # 8 desk minutes

    clock.advance(minutes=52)
    world.write(b, "rto")  # returned 125 minutes after the attempt
    with ctx.db.tx() as conn:
        handoffs.open(conn, b, "change_after_booking", clock.now())  # nobody has taken it

    n = numbers(desk)
    assert n["eligible"]["value"] == 5
    assert (n["contacted"]["display"], n["contacted"]["counts"]) == ("80.0%", "4 of 5")
    assert (n["contacted_30"]["display"], n["contacted_30"]["counts"]) == (
        "50.0%",
        "2 of 4",
    )  # B, F of B C D F
    assert (n["resolved"]["display"], n["resolved"]["counts"]) == ("60.0%", "3 of 5")
    assert (n["rescued"]["display"], n["rescued"]["counts"]) == ("40.0%", "2 of 5")
    assert n["delivered"]["display"] == "not available from the TMS yet"
    assert (
        n["resolve_median"]["value"] == 125 and n["resolve_median"]["display"] == "2 h 5 min"
    )  # 70 125 2940
    assert n["resolve_p90"]["value"] == 2377 and n["resolve_p90"]["display"] == "39 h 37 min"
    assert n["cost_automated"]["display"] == "INR 2.05"  # 5 × 0.82 ÷ 2
    assert n["cost_with_desk"]["display"] == "INR 17.65"  # (4.10 + 8 × 2.40 + 12) ÷ 2
    assert (
        "1 of 2 do" in n["cost_with_desk"]["definition"] and "(assumed)" in n["cost_automated"]["definition"]
    )
    assert n["handoffs"]["value"] == 50 and n["handoffs"]["display"] == "too few to judge"  # B, C of A B C F
    assert n["by_reason"] == [
        {"reason": "Fixed, no slot", "chats": 1},
        {"reason": "Change after booking", "chats": 1},
    ]


def test_no_division_by_zero(desk):
    n = numbers(desk)
    for key in ("contacted", "contacted_30", "resolved", "rescued", "resolve_median", "resolve_p90"):
        assert n[key]["display"] == "n/a" and n[key]["value"] is None
    assert n["cost_automated"]["display"] == n["cost_with_desk"]["display"] == "n/a"
    for key in ("handoffs", "disagree", "pauses", "repeats", "wrong"):
        assert n[key]["display"] == "too few to judge" and n[key]["level"] is None
    for key in ("after_stop", "after_override", "writes_no_yes", "reader_errors", "odd_version"):
        assert n[key]["value"] == 0 and n[key]["level"] == "ok"


def test_the_five_reader_numbers_with_their_levels(desk, ctx, make_chat, world, clock):
    """25 chats, 50 messages, 13 booked, 9 handed over."""
    chats = [make_chat(ctx) for _ in range(25)]
    for cid in chats:
        ctx.chat.start(cid)
    for cid in chats[:13]:
        world.write(cid)
    with ctx.db.tx() as conn:
        for cid in chats[:9]:
            handoffs.open(conn, cid, "asked_human", clock.now())
    for n in range(50):
        fields = {"label_at": clock.now(), "reader_right": 1, "label_act": "request_slot", "sample_prob": 1.0}
        if n < 6:  # 6 pauses, 2 of them needless and so wrong
            fields.update(status="pause", label_act="opt_out" if n >= 2 else "deny", reader_right=int(n >= 2))
        if n < 15:
            fields.update(rules_act="confirm", clf_act="deny")
        elif n < 20:
            fields.update(clf_act="deny")  # the rules said nothing: not a disagreement
        if n < 10:
            fields.update(action_taken="asked_again")
        world.reading(chats[n % 25], **fields)

    n = numbers(desk)
    assert (n["handoffs"]["value"], n["handoffs"]["level"]) == (36, "amber")  # 9 of 25, red from (520-82)/12
    assert n["handoffs"]["levels"] == "Amber from 30, red from 36.5."
    assert (n["disagree"]["display"], n["disagree"]["level"]) == ("30.0", "amber")
    assert (n["pauses"]["display"], n["pauses"]["level"]) == ("12.0", "red")
    assert "Needless: 2 of 6 checked" in n["pauses"]["counts"]
    assert (n["repeats"]["display"], n["repeats"]["level"]) == ("0.40", "amber")  # 10 of 25 replying chats
    # 2 of 50 checked. A needless pause did nothing wrong
    assert (n["wrong"]["display"], n["wrong"]["level"]) == ("0.0", "ok")
    assert (n["needless"]["display"], n["needless"]["level"]) == ("4.0", None)


def test_wrong_readings_are_weighted_by_how_likely_they_were_checked(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    for right, chance in [(0, 1.0), (1, 1.0), (1, 0.1), (0, 0.5)]:
        world.reading(cid, label_at=clock.now(), reader_right=right, sample_prob=chance, label_act="deny")
    n = numbers(desk)
    assert round(n["wrong"]["value"], 4) == round((1 + 2) / (1 + 1 + 10 + 2) * 100, 4)
    assert n["wrong"]["display"] == "too few to judge"


def test_no_bookings_makes_any_handoff_red_but_none_is_fine(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    ctx.chat.start(cid)
    for _ in range(50):
        world.reading(cid)
    assert numbers(desk)["handoffs"]["level"] == "ok"
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, "unclear", clock.now())
    assert numbers(desk)["handoffs"]["level"] == "red"


@pytest.mark.usefixtures("overrides_on")
def test_the_zero_counts(desk, ctx, make_chat, world, clock):
    def smuggle(cid):  # a message saved without `messages.send`: the fault these numbers are there to catch
        world.sql(
            "INSERT INTO message (id, conversation_id, seq, sender, body, created_at) "
            "VALUES (gen_random_uuid(), %s, 99, 'bot', 'x', %s)",
            cid,
            clock.now(),
        )

    stopped, popup, overridden = make_chat(ctx), make_chat(ctx), make_chat(ctx)
    ctx.chat.start(stopped)
    for cid in (popup, overridden):
        desk.take(cid)
    ctx.chat.opt_out(stopped, "customer")
    world.stop(popup)
    world.stop(overridden)
    assert desk.chat(overridden, "stop-override").status_code == 200
    clock.advance(seconds=1)
    assert desk.say(overridden, "one").status_code == desk.say(overridden, "two").status_code == 200
    assert numbers(desk)["after_stop"]["value"] == 0  # the STOP reply is allowed
    smuggle(stopped)
    smuggle(popup)

    good, bad, operators = make_chat(ctx), make_chat(ctx), make_chat(ctx)
    world.write(good)
    world.write(bad, by="message:99")  # no such yes
    world.write(operators, by="operator:Fatima")

    world.reading(good, model_version="old")  # before the running model first answered
    clock.advance(seconds=1)
    world.reading(good, why="reader_error")
    clock.advance(seconds=1)
    world.reading(good, model_version="surprise")
    world.reading(make_chat(ctx, mode="eval"), why="reader_error", model_version="surprise")

    n = numbers(desk)
    assert n["after_stop"]["value"] == 2 and n["after_stop"]["level"] == "red"
    assert n["after_override"]["value"] == 2 and n["after_override"]["level"] == "red"
    assert n["writes_no_yes"]["value"] == 1
    assert n["reader_errors"]["value"] == 1
    assert n["odd_version"]["value"] == 1
