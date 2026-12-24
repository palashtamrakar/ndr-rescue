"""The STOP pop-up, the override, its report row and the hand-back rule."""

import pytest
from conftest import Desk, nowhere

pytestmark = pytest.mark.usefixtures("overrides_on")


def running(ctx, make_chat, world, person, **kw):
    cid = make_chat(ctx, **kw)
    person.take(cid)
    world.stop(cid)
    return cid


def report(boss) -> list[dict]:
    response = boss.get("/overrides")
    assert response.status_code == 200
    return response.json()["overrides"]


def test_the_popup_locks_the_chat_and_counts_from_the_stop(desk, other, ctx, make_chat, world, clock):
    cid = running(ctx, make_chat, world, desk)
    clock.advance(seconds=3)
    view = desk.view(cid)
    assert view["stop"] == {"seconds_left": 7.0, "total": 10, "can_override": True}
    assert "STOP" in view["reply_locked"] and "STOP" in view["booking"]["locked"]
    assert other.view(cid)["stop"]["can_override"] is False
    assert desk.get("/conversations").json()["my_stops"] == [str(cid)]
    assert other.get("/conversations").json()["my_stops"] == []
    before = len(world.sql("SELECT 1 FROM message"))
    assert desk.say(cid, "wait!").status_code == 409
    for person, action in ((other, "takeover"), (desk, "handback"), (desk, "close")):
        assert person.chat(cid, action).status_code == 409
    assert len(world.sql("SELECT 1 FROM message")) == before
    assert other.chat(cid, "stop-override").status_code == 409  # it is not their chat
    assert world.sql("SELECT 1 FROM stop_override") == []


def test_no_click_opts_the_customer_out_and_the_page_can_tell(desk, ctx, make_chat, world, clock):
    cid = running(ctx, make_chat, world, desk)
    clock.advance(seconds=10)
    world.runner.run_due()
    view = desk.view(cid)
    assert view["stop"] is None and view["chat"]["opted_out"] and view["chat"]["opted_out_by"] == "timer"
    assert desk.chat(cid, "stop-override").status_code == 409
    assert world.sql("SELECT 1 FROM stop_override") == []


def test_a_late_override_is_refused_even_if_the_timer_job_is_behind(desk, ctx, make_chat, world, clock):
    cid = running(ctx, make_chat, world, desk)
    clock.advance(seconds=10)  # the job has not run
    late = desk.chat(cid, "stop-override")
    assert late.status_code == 409 and "opted out" in late.json()["detail"]
    assert world.conv(cid)["suppressed"] and world.sql("SELECT 1 FROM stop_override") == []


def test_opt_out_and_close_is_not_an_override(desk, boss, ctx, make_chat, world):
    cid = running(ctx, make_chat, world, desk)
    assert desk.chat(cid, "opt-out").status_code == 200
    assert world.conv(cid)["phase"] == "OPTED_OUT" and report(boss) == []


def test_an_override_is_reported_and_later_messages_are_red(desk, other, boss, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    desk.take(cid)
    assert desk.say(cid, "Hello, this is Fatima.").status_code == 200
    world.stop(cid)
    clock.advance(seconds=4)
    assert desk.chat(cid, "stop-override").status_code == 200
    assert report(boss)[0]["messages_after"] == 0
    for text in ("Did you mean the delivery?", "We can come tomorrow."):
        assert desk.say(cid, text).status_code == 200

    (row,) = report(boss)
    assert row["operator"] == "Fatima" and row["conversation_id"] == str(cid) and row["messages_after"] == 2
    assert row["awb"] == world.conv(cid)["awb"] and row["test"] is False and row["reviewed_at"] is None
    assert row["stop_at"] < row["override_at"]

    view = desk.view(cid)
    assert [m["after_override"] for m in view["messages"] if m["from"] == "operator"] == [False, True, True]
    assert view["chat"]["override_by"] == "Fatima" and view["reply_locked"] is None
    other.take(cid)
    assert "Only Fatima" in other.say(cid, "me too").json()["detail"]


def test_after_an_override_hand_back_and_close_opt_the_customer_out(desk, ctx, make_chat, world, monkeypatch):
    resumed = []
    monkeypatch.setattr(ctx.chat, "resume", resumed.append)
    for action in ("handback", "close"):
        cid = running(ctx, make_chat, world, desk)
        assert desk.chat(cid, "stop-override").status_code == 200
        done = desk.chat(cid, action)
        assert done.status_code == 200 and done.json()["opted_out"]
        conv = world.conv(cid)
        assert conv["suppressed"] and conv["phase"] == "OPTED_OUT"
    assert resumed == []


def test_the_report_is_complete_newest_first_and_each_row_counts_its_own_messages(
    desk, boss, ctx, make_chat, world, clock
):
    first = running(ctx, make_chat, world, desk)
    desk.chat(first, "stop-override")
    desk.say(first, "one")
    clock.advance(minutes=1)
    world.stop(first)  # a second STOP in the same chat
    desk.chat(first, "stop-override")
    desk.say(first, "two")
    desk.say(first, "three")
    clock.advance(minutes=1)
    tester = running(ctx, make_chat, world, desk, mode="eval")
    desk.chat(tester, "stop-override")

    rows = report(boss)
    assert [(r["conversation_id"], r["messages_after"], r["test"]) for r in rows] == [
        (str(tester), 0, True),
        (str(first), 2, False),
        (str(first), 1, False),
    ]
    assert boss.get("/overrides").json()["unseen"] == 3


def test_only_a_manager_opens_the_report_or_marks_a_row(desk, boss, app, ctx, make_chat, world, clock):
    cid = running(ctx, make_chat, world, desk)
    desk.chat(cid, "stop-override")
    row_id = report(boss)[0]["id"]
    assert desk.get("/overrides").status_code == 403
    assert desk.post(f"/overrides/{row_id}/seen").status_code == 403
    assert desk.get("/conversations").json()["unseen_overrides"] == 0
    assert boss.get("/conversations").json()["unseen_overrides"] == 1

    before = world.sql("SELECT * FROM stop_override")[0]
    clock.advance(hours=1)
    assert boss.post(f"/overrides/{row_id}/seen").json() == {"ok": True, "reviewed_by": "Ritu"}
    after = world.sql("SELECT * FROM stop_override")[0]
    assert {k for k in after if after[k] != before[k]} == {"reviewed_at", "reviewed_by"}
    assert after["reviewed_at"] == clock.now() and after["reviewed_by"] == "human:Ritu"

    clock.advance(hours=1)
    second = Desk(app, "Karan", "test-manager")
    assert second.post(f"/overrides/{row_id}/seen").json()["reviewed_by"] == "Ritu"  # the first mark stays
    assert world.sql("SELECT * FROM stop_override")[0] == after
    assert boss.get("/conversations").json()["unseen_overrides"] == 0
    assert report(boss)[0]["reviewed_by"] == "Ritu"
    assert boss.post(f"/overrides/{nowhere()}/seen").status_code == 404
