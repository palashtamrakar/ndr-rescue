"""Notes, passing a case on, opening a closed one again, and the full phone number."""

import pytest
from conftest import Desk

from console import purge
from core import conversations, handoffs

WHY = "The rider did not come, and they wrote to the shop"


@pytest.fixture
def case(desk, ctx, make_chat):
    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, "asked_human", ctx.clock.now())
    desk.take(cid)
    return cid


def titles(who, cid):
    return [(e["title"], e.get("by")) for e in who.get(f"/conversations/{cid}/timeline").json()["entries"]]


# ---- notes
def test_a_note_is_for_colleagues_only(desk, other, app, world, case):
    assert (
        other.post(f"/conversations/{case}/notes", {"text": " Call 0000012345 after six "}).status_code == 200
    )
    (note,) = desk.view(case)["notes"]
    assert (note["by"], note["text"]) == ("Ravi", "Call ••••2345 after six")
    assert ("Note written", "Ravi") in titles(desk, case)
    page = Desk(app, "", "").web.get(f"/c/{world.conv(case)['public_token']}")
    assert "after six" not in page.text and not world.sql(
        "SELECT 1 FROM message WHERE body LIKE '%%after six%%'"
    )
    for bad in ("", "   ", "x" * 1001):
        assert other.post(f"/conversations/{case}/notes", {"text": bad}).status_code == 422


def test_notes_go_with_the_old_chat(desk, ctx, world, clock, case):
    desk.post(f"/conversations/{case}/notes", {"text": "A note"})
    desk.chat(case, "close")
    clock.advance(days=ctx.settings.keep_days + 1)
    purge.purge(ctx)
    assert world.sql("SELECT 1 FROM desk_note") == [] == world.sql("SELECT 1 FROM conversation")


# ---- passing on
def test_a_case_goes_to_a_colleague_with_a_note(desk, other, world, case):
    assert desk.view(case)["colleagues"] == ["Ravi"]
    assert desk.chat(case, "pass", {"to": "Ravi", "note": "Wants the evening"}).status_code == 200
    seen = other.view(case)
    assert seen["chat"]["mine"] and seen["notes"][0]["text"] == "Wants the evening"
    assert desk.say(case, "Hello").status_code == 409 and other.say(case, "Hello").status_code == 200
    assert ("Passed on", "Fatima") in titles(desk, case)


def test_or_to_whoever_takes_it_first(desk, other, world, case):
    assert desk.chat(case, "pass", {"to": None}).status_code == 200
    assert (world.conv(case)["owner"], world.conv(case)["phase"]) == ("bot", "NEEDS_DESK")
    assert [c["id"] for c in other.get("/conversations", who="free").json()["chats"]] == [str(case)]


def test_only_my_own_case_and_only_to_somebody_we_know(desk, other, boss, world, case):
    assert other.chat(case, "pass", {"to": None}).status_code == 409
    assert desk.chat(case, "pass", {"to": "Nobody"}).status_code == 422
    world.sql("UPDATE desk_person SET blocked = true WHERE email = 'ravi@dellivery.com'")
    assert desk.chat(case, "pass", {"to": "Ravi"}).status_code == 422
    boss.post("/override-switch", {"allowed": True})
    world.stop(case)
    assert desk.chat(case, "pass", {"to": None}).status_code == 409  # the pop-up waits
    assert desk.post(f"/conversations/{case}/stop-override").status_code == 200
    assert desk.chat(case, "pass", {"to": None}).status_code == 409


def test_the_colleague_gets_their_own_15_minutes(desk, other, ctx, world, clock, case):
    from console import takeover

    world.customer(case, "hello?")
    clock.advance(minutes=14)
    desk.chat(case, "pass", {"to": "Ravi"})
    clock.advance(minutes=14)
    takeover.free_quiet(ctx)
    assert world.conv(case)["owner"] == "human:Ravi"


# ---- opening again
def test_a_closed_case_is_open_again_with_a_reason(desk, other, world, case):
    assert (
        desk.view(case)["can_reopen"] is False
        and desk.chat(case, "reopen", {"reason": WHY}).status_code == 409
    )
    desk.chat(case, "close")
    assert other.view(case)["can_reopen"]
    assert other.chat(case, "reopen", {"reason": "ok"}).status_code == 422
    assert other.chat(case, "reopen", {"reason": WHY}).status_code == 200
    conv, seen = world.conv(case), other.view(case)
    assert (conv["owner"], conv["phase"], conv["desk_reason"]) == ("human:Ravi", "NEEDS_DESK", "reopened")
    assert seen["notes"][0]["text"] == f"Opened again: {WHY}" and ("Case opened again", "Ravi") in titles(
        other, case
    )
    assert other.say(case, "Hello, this is Ravi.").status_code == 200
    assert other.chat(case, "close").status_code == 200


def test_a_stop_can_never_be_opened_again(desk, boss, ctx, world, case):
    desk.chat(case, "close")
    epoch = desk.epoch(case)
    ctx.chat.opt_out(case, "customer")
    assert desk.view(case)["can_reopen"] is False
    for who in (desk, boss):
        assert who.post(f"/conversations/{case}/reopen", {"epoch": epoch, "reason": WHY}).status_code == 409
        assert who.chat(case, "reopen", {"reason": WHY}).status_code == 409
    assert world.conv(case)["suppressed"] and desk.say(case, "Hello").status_code == 409


def test_nor_after_a_stop_in_another_chat_of_the_same_person(desk, ctx, world, case):
    desk.chat(case, "close")
    with ctx.db.tx() as conn:  # saved at the same moment, so this chat is not marked yet
        hashed = conversations.ndr_of(conn, case)["phone_hash"]
        conn.execute("INSERT INTO opt_out (scope_key) VALUES ('person:' || %s)", (hashed,))
    assert desk.chat(case, "reopen", {"reason": WHY}).status_code == 409


# ---- the full number
def test_the_number_is_shown_and_the_look_is_written_down(desk, ctx, world, case):
    awb = world.conv(case)["awb"]
    full = ctx.courier.ndrs[awb].phone
    assert full not in desk.get(f"/conversations/{case}").text
    shown = desk.post(f"/conversations/{case}/phone")
    assert shown.json() == {"phone": full} and shown.headers["cache-control"] == "no-store"
    desk.post(f"/conversations/{case}/phone")
    assert titles(desk, case).count(("Looked at the full phone number", "Fatima")) == 2  # every look
    for table in ("event", "desk_note", "conversation", "ndr_event", "message"):
        assert not [r for r in world.sql(f"SELECT t::text AS row FROM {table} t") if full in r["row"]], table


def test_only_for_whoever_has_the_case_and_never_after_a_stop(desk, other, boss, ctx, world, case):
    for who in (other, boss):
        assert who.post(f"/conversations/{case}/phone").status_code == 409
    ctx.chat.opt_out(case, "customer")
    assert desk.post(f"/conversations/{case}/phone").status_code == 409
    assert world.sql("SELECT 1 FROM event WHERE kind = 'phone_seen'") == []


def test_when_the_courier_does_not_answer(desk, ctx, world, case):
    ctx.courier.down = True
    assert desk.post(f"/conversations/{case}/phone").status_code == 503
    ctx.courier.down = False
    ctx.courier.ndrs.clear()
    assert desk.post(f"/conversations/{case}/phone").status_code == 404
    assert world.sql("SELECT 1 FROM event WHERE kind = 'phone_seen'") == []
