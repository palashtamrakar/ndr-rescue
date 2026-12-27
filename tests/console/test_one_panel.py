"""What the desk's pages need to show each fact once and to offer the one button that helps (reviews/ui_ux.md, D1 to D9)."""

from datetime import date

import pytest
from test_handoff_desk import only, rows, to_desk

from console.card import NEXT
from core import messages
from core.types import WriteResult


def options(ctx, cid, text: str, *labels: str):
    """A message of the bot with its buttons."""
    said = [{"label": label, "send": str(n)} for n, label in enumerate(labels, 1)]
    with ctx.db.tx() as conn:
        assert messages.send(conn, cid, text, ctx.clock.now(), options=said)


# ---- D3: free, mine, all
def test_the_views_count_their_chats_and_the_page_opens_on_the_right_one(desk, other, boss, ctx, make_chat):
    a, b, _quiet = make_chat(ctx, awb="A"), make_chat(ctx, awb="B"), make_chat(ctx, awb="C")
    to_desk(ctx, a, "asked_human")
    to_desk(ctx, b, "unclear")
    desk.take(a)
    seen = desk.get("/conversations", who="start").json()
    assert seen["who"] == "free" and [c["awb"] for c in seen["chats"]] == ["B"]
    assert {k: seen["views"][k] for k in ("free", "mine", "all")} == {"free": 1, "mine": 1, "all": 3}
    assert other.get("/conversations", who="start").json()["views"]["mine"] == 0
    assert boss.get("/conversations", who="start").json()["who"] == "all"
    assert sum(seen["group_counts"].values()) == 1


@pytest.mark.usefixtures("overrides_on")
def test_a_stop_that_waits_is_in_every_view(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    world.stop(cid)
    for who in ("free", "mine", "waits", ""):
        assert only(other, who=who)["stop_waiting"], who


def test_a_row_says_what_is_at_stake(desk, ctx, make_chat):
    make_chat(ctx, awb="COD", payment_mode="COD", cod_amount=449, attempt_no=2)
    make_chat(ctx, awb="PAID", payment_mode="PREPAID", cod_amount=0, attempt_no=1)
    found = {c["awb"]: c for c in rows(desk)}
    assert found["COD"]["cash"] == 449 and found["COD"]["attempt"] == "2nd"
    assert found["PAID"]["cash"] is None and found["PAID"]["attempt"] == "1st"


# ---- D1: the button that does the next step
@pytest.mark.parametrize("reason", NEXT)
def test_every_free_case_offers_take_over(desk, ctx, make_chat, reason):
    cid = make_chat(ctx)
    to_desk(ctx, cid, reason)
    assert desk.view(cid)["card"]["action"] == "take_over"


@pytest.mark.usefixtures("overrides_on")
def test_the_button_of_a_case_i_have(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "no_reply")
    desk.take(cid)
    assert desk.view(cid)["card"]["action"] == "phone"
    world.customer(cid, "hello?")
    assert desk.view(cid)["card"]["action"] is None  # an answer is due, and the box to write in is there
    world.stop(cid)
    assert desk.view(cid)["card"]["action"] is None


def test_a_change_that_was_never_confirmed_offers_the_check(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.write(cid, result=WriteResult("unknown"))
    world.sql("UPDATE tms_write SET state = 'needs_human' WHERE conversation_id = %s", cid)
    to_desk(ctx, cid, "write_unknown")
    desk.take(cid)
    card = desk.view(cid)["card"]
    assert card["action"] == "recheck" and card["state"] == {"colour": "amber", "headline": "Change not confirmed"}


# ---- D2: the band of the label
def test_the_band_is_green_only_after_the_courier_confirmed(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    assert desk.view(cid)["card"]["state"] == {"colour": "amber", "headline": "No new delivery booked"}
    world.write(cid)
    state = desk.view(cid)["card"]["state"]
    assert (state["colour"], state["headline"]) == ("green", "Thursday 24 December, evening")


def test_a_change_the_courier_refused_says_why(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.write(cid, "address", result=WriteResult("rejected", code="BAD_PINCODE"))
    to_desk(ctx, cid, "write_rejected")
    assert "pincode is not valid" in desk.view(cid)["card"]["why"]


def test_the_table_of_times_has_the_same_slots_as_the_list(desk, ctx, make_chat):
    booking = desk.view(make_chat(ctx))["booking"]
    inside = {(day["date"], slot) for day in booking["table"] for slot in day["free"]}
    assert inside == {(s["date"], s["slot"]) for s in booking["slots"]} and inside
    assert all(date.fromisoformat(d["date"]).weekday() != 6 for d in booking["table"])


# ---- D6: the words of a button, and real dates
def test_a_tapped_number_shows_the_words_of_its_button(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    options(ctx, cid, "When?", "Thursday 24 December, evening", "Another day / Another time")
    world.customer(cid, "1")
    world.customer(cid, "tomorrow please")
    last = desk.view(cid)["messages"][-2:]
    assert (last[0]["text"], last[0]["tapped"]) == ("1", "Thursday 24 December, evening") and last[1]["tapped"] is None


def test_a_reading_names_the_real_day(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.reading(cid, day="TOMORROW", slot="morning")
    world.reading(cid, day="UNCLEAR")
    first, second = (m["reading"]["when"] for m in desk.view(cid)["messages"][-2:])
    assert first.endswith("December, morning") and second is None


# ---- D4: nobody can judge "1" without the question
def test_check_the_bot_shows_the_question_and_what_was_picked(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    options(ctx, cid, "When?", "Thursday, evening", "Friday, morning")
    world.reading(cid, text="2")
    (item,) = desk.get("/readings").json()["readings"]
    assert item["question"]["text"] == "When?"
    assert item["question"]["options"] == [
        {"label": "Thursday, evening", "picked": False},
        {"label": "Friday, morning", "picked": True},
    ]


# ---- D9: a history for people
def test_the_short_history_tells_each_thing_once(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "asked_human")
    desk.take(cid)
    world.write(cid)
    entries = desk.get(f"/conversations/{cid}/timeline").json()["entries"]
    told = [e["told"] for e in entries if e["told"]]
    assert "Came to the desk: Asked for a person" in told and "Taken over by Fatima" in told
    assert [t for t in told if "24 December" in t] == ["Delivery booked for Thursday 24 December, evening, confirmed"]
    assert len(told) < len(entries) and not any("message" in t.lower() for t in told)


# ---- D8: the four figures
def test_the_top_figures_have_goals_only_where_the_client_set_one(desk, ctx, make_chat, world, clock):
    empty = desk.get("/metrics").json()["top"]
    assert all(item["met"] is None for item in empty)
    cid = make_chat(ctx)
    world.write(cid)
    data = desk.get("/metrics").json()
    top = {item["key"]: item for item in data["top"]}
    assert list(top) == ["rescued", "resolve_median", "cost_with_desk", "contacted_30"]
    assert top["rescued"]["goal"] is None and top["rescued"]["met"] is None
    assert top["resolve_median"]["met"] is True and top["cost_with_desk"]["met"] is True
    assert data["flow"][0][1] == data["flow"][-1][1] == 1
