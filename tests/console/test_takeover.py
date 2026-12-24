from threading import Barrier, Thread

from conftest import nowhere

from core import handoffs, proposals
from core.types import WriteResult


def sent(world, cid) -> list[str]:
    return [
        r["body"]
        for r in world.sql(
            "SELECT body FROM message WHERE conversation_id = %s AND sender <> 'customer'", cid
        )
    ]


def test_two_takeovers_one_wins_and_the_loser_is_told_who(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    gate, answers = Barrier(2), {}

    def click(person):
        gate.wait()
        answers[person.name] = person.post(f"/conversations/{cid}/takeover", {"epoch": 0})

    threads = [Thread(target=click, args=(p,)) for p in (desk, other)]
    [t.start() for t in threads], [t.join() for t in threads]
    won = [name for name, r in answers.items() if r.status_code == 200]
    assert len(won) == 1
    lost = answers["Ravi" if won[0] == "Fatima" else "Fatima"]
    assert lost.status_code == 409 and lost.json()["detail"] == f"{won[0]} has this chat."
    assert world.conv(cid)["owner"] == f"human:{won[0]}" and world.conv(cid)["owner_epoch"] == 1
    assert len(world.sql("SELECT 1 FROM event WHERE kind = 'taken_over'")) == 1


def test_a_chat_can_be_taken_from_a_colleague_on_purpose(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    other.take(cid)
    assert world.conv(cid)["owner"] == "human:Ravi"


def test_only_the_person_who_runs_the_chat_writes_in_it(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    early = desk.say(cid, "hi")
    assert early.status_code == 409 and "Take it over" in early.json()["detail"]
    desk.take(cid)
    assert desk.say(cid, "  Hello, this is Fatima.  ").status_code == 200
    refused = other.say(cid, "hi")
    assert refused.status_code == 409 and "Fatima has this chat" in refused.json()["detail"]
    assert desk.say(cid, "   ").status_code == 422 and desk.say(cid, "x" * 2001).status_code == 422
    assert sent(world, cid) == ["Hello, this is Fatima."]
    assert world.sql("SELECT sender FROM message")[0]["sender"] == "human:Fatima"


def test_a_message_typed_before_the_chat_changed_hands_is_not_sent(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    seen = desk.epoch(cid)
    other.take(cid)
    desk.take(cid)  # hers again, but the chat moved on since she looked
    refused = desk.post(f"/conversations/{cid}/messages", {"epoch": seen, "text": "old draft"})
    assert refused.status_code == 409 and refused.json()["detail"].startswith("Not sent.")
    assert sent(world, cid) == []


def test_nothing_is_sent_after_an_opt_out(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    assert other.chat(cid, "opt-out").status_code == 200  # anyone may stop messages
    refused = desk.say(cid, "are you there?")
    assert refused.status_code == 409 and "opted out" in refused.json()["detail"]
    assert sent(world, cid) == ["You will not get any more messages from us."]
    view = desk.view(cid)
    assert view["reply_locked"] and view["booking"]["locked"] and view["chat"]["opted_out_by"] == "human:Ravi"
    for action in ("takeover", "handback", "close"):
        assert desk.chat(cid, action).status_code == 409
    assert desk.chat(cid, "opt-out").status_code == 200  # a second click changes nothing
    assert len(sent(world, cid)) == 1


def test_hand_back_voids_the_read_back_and_resumes_the_bot(desk, other, ctx, make_chat, world, monkeypatch):
    cid = make_chat(ctx)
    resumed = []
    monkeypatch.setattr(ctx.chat, "resume", resumed.append)
    assert desk.chat(cid, "handback").status_code == 409  # the bot already has it
    desk.take(cid)
    assert other.chat(cid, "handback").status_code == 409
    with ctx.db.tx() as conn:
        proposals.create(conn, cid, "rto", {"reason": "not_ordered"}, "customer", ctx.clock.now())
    world.sql("UPDATE conversation SET stop_check = true WHERE id = %s", cid)
    assert desk.chat(cid, "handback").status_code == 200
    conv = world.conv(cid)
    assert conv["owner"] == "bot" and not conv["stop_check"] and conv["current_proposal_id"] is None
    assert world.sql("SELECT status FROM proposal")[0]["status"] == "void" and resumed == [cid]


def test_hand_back_says_so_if_the_bot_cannot_restart(desk, ctx, make_chat, monkeypatch):
    cid = make_chat(ctx)
    desk.take(cid)

    def broken(_):
        raise RuntimeError("no")

    monkeypatch.setattr(ctx.chat, "resume", broken)
    assert "could not restart" in desk.chat(cid, "handback").json()["warning"]


def test_closing_a_case(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, "asked_human", clock.now())
    assert desk.chat(cid, "close").status_code == 409  # take it over first, so desk time is measured
    desk.take(cid)
    clock.advance(minutes=7)
    assert desk.chat(cid, "close").status_code == 200
    conv = world.conv(cid)
    assert (conv["phase"], conv["desk_reason"], conv["owner"]) == ("CLOSED_POLITELY", None, "bot")
    handoff = world.sql("SELECT * FROM handoff")[0]
    assert (handoff["closed_at"] - handoff["taken_at"]).seconds == 420
    assert world.sql("SELECT actor FROM event WHERE kind = 'operator_action'")[0]["actor"] == "human:Fatima"


def test_closing_keeps_a_booking_and_waits_for_an_open_write(desk, ctx, make_chat, world):
    booked, waiting = make_chat(ctx), make_chat(ctx)
    world.write(booked)
    world.write(waiting, result=WriteResult("unknown"))
    for cid in (booked, waiting):
        desk.take(cid)
    assert desk.chat(booked, "close").status_code == 200 and world.conv(booked)["phase"] == "BOOKED"
    refused = desk.chat(waiting, "close")
    assert refused.status_code == 409 and "still being confirmed" in refused.json()["detail"]


def test_an_unknown_chat_is_404(desk):
    cid = nowhere()
    assert desk.get(f"/conversations/{cid}").status_code == 404
    assert desk.get(f"/conversations/{cid}/timeline").status_code == 404
    for action, body in (
        ("takeover", {"epoch": 0}),
        ("handback", {"epoch": 0}),
        ("close", {"epoch": 0}),
        ("messages", {"epoch": 0, "text": "hi"}),
        ("actions", {"epoch": 0, "op": "payment_mode", "agreed": True}),
        ("opt-out", {}),
        ("stop-override", {}),
        ("flag", {}),
    ):
        assert desk.post(f"/conversations/{cid}/{action}", body).status_code == 404, action
