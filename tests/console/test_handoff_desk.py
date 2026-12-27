"""What the desk sees and may do (reviews/handoff_review.md, steps 5 to 9)."""

from datetime import datetime, timedelta

import pytest
from conftest import Desk
from psycopg.types.json import Jsonb

from core import handoffs
from core.types import WriteResult

GROUP = "Customer is waiting for an answer"


def to_desk(ctx, cid, *reasons, **more):
    for reason in reasons:
        with ctx.db.tx() as conn:
            handoffs.open(conn, cid, reason, ctx.clock.now(), **more)


def rows(desk, **filters) -> list[dict]:
    data = desk.get("/conversations", **filters).json()
    return [{**c, "group": data["groups"][c["group"]]} for c in data["chats"]]


def only(desk, **filters) -> dict:
    (row,) = rows(desk, **filters)
    return row


# ---- H14: the most urgent reason shows, and no reason is lost
@pytest.mark.parametrize(
    "first, then, shown, also",
    [
        ("write_unknown", "stop_check", "stop_check", ["write_unknown"]),
        ("fixed_no_slot", "unclear", "fixed_no_slot", ["unclear"]),
        ("fixed_no_slot", "asked_human", "asked_human", ["fixed_no_slot"]),
        ("stop_check", "asked_human", "stop_check", ["asked_human"]),
        ("write_unknown", "asked_human", "write_unknown", ["asked_human"]),
        ("unclear", "serious", "serious", ["unclear"]),
        ("no_reply", "no_reply", "no_reply", []),
    ],
)
def test_the_most_urgent_reason_shows_and_the_others_are_found(desk, ctx, make_chat, world, first, then, shown, also):
    cid = make_chat(ctx)
    to_desk(ctx, cid, first, then, first)
    row = only(desk)
    assert (row["desk_reason"], row["also"]) == (shown, also)
    assert desk.view(cid)["card"]["also"] == also
    for reason in (first, then):
        assert len(rows(desk, desk_reason=reason)) == 1
    assert rows(desk, desk_reason="not_found") == []


def test_a_closed_case_leaves_nothing_behind(desk, ctx, make_chat, clock):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "write_unknown", "stop_check")
    desk.take(cid)
    assert desk.chat(cid, "handback").status_code == 200
    to_desk(ctx, cid, "no_reply")
    assert (only(desk)["desk_reason"], only(desk)["also"]) == ("no_reply", [])


# ---- H6: the kind of report is on the card
def test_a_serious_case_says_what_was_reported(desk, ctx, make_chat):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "serious", about="fraud")
    assert only(desk)["group"] == "Serious report"
    assert "fraud" in desk.view(cid)["card"]["why"].lower()


# ---- H12: an unconfirmed change cannot be closed away
def test_close_and_hand_back_wait_for_an_unconfirmed_change(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.write(cid, result=WriteResult("unknown", "mismatch"))
    world.sql("UPDATE tms_write SET state = 'needs_human'")
    desk.take(cid)
    for action in ("close", "handback"):
        r = desk.chat(cid, action)
        assert r.status_code == 409 and r.json()["detail"] == "A change was never confirmed. Check it with the courier first."
    assert world.conv(cid)["desk_reason"] == "write_unknown"
    world.sql("UPDATE tms_write SET state = 'succeeded'")
    assert desk.chat(cid, "close").status_code == 200


# ---- H15: chats that still need a person
def test_a_customer_who_waits_for_their_operator_is_not_in_everything_else(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    world.write(cid, by="operator:Fatima")
    assert only(desk)["group"] == "Everything else"
    world.customer(cid, "please change it to friday morning")
    assert only(desk)["group"] == GROUP and only(desk)["waits"]
    desk.say(cid, "I will look.")
    assert only(desk)["group"] == "Everything else"


@pytest.mark.parametrize("op", ["address", "payment_mode"])
def test_a_fix_by_the_desk_still_needs_a_slot(desk, ctx, make_chat, world, op):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "asked_human")
    desk.take(cid)
    world.write(cid, op, by="operator:Fatima")
    assert only(desk)["desk_reason"] == "fixed_no_slot" and only(desk)["group"] == "Fixed, no slot"
    world.write(cid, by="operator:Fatima")
    assert only(desk)["desk_reason"] is None and world.conv(cid)["phase"] == "BOOKED"


# ---- H10 and H27: overdue, free, mine
def test_overdue_cases_are_marked_and_come_first(desk, ctx, make_chat, clock):
    new, old = make_chat(ctx, awb="NEW"), make_chat(ctx, awb="OLD")
    to_desk(ctx, old, "unclear")
    clock.advance(minutes=2)
    to_desk(ctx, new, "unclear")
    clock.advance(minutes=59)
    data = desk.get("/conversations").json()
    assert [(c["awb"], c["overdue"]) for c in data["chats"]] == [("OLD", True), ("NEW", False)]
    assert data["overdue"] == 1 and data["alerts"] == [str(old)]


def test_a_taken_case_is_overdue_when_the_customer_waits(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "unclear")
    desk.take(cid)
    clock.advance(minutes=90)
    assert not only(desk)["overdue"]
    world.customer(cid, "hello?")
    clock.advance(minutes=61)
    assert only(desk)["overdue"]


def test_free_cases_come_before_taken_ones(desk, other, ctx, make_chat, clock):
    chats = []
    for awb in ("A", "B", "C"):
        chats.append(make_chat(ctx, awb=awb, attempt_no=2))
        to_desk(ctx, chats[-1], "unclear")
        clock.advance(minutes=1)
    make_chat(ctx, awb="NOT_AT_THE_DESK")
    desk.take(chats[0])
    assert [c["awb"] for c in rows(other)][:3] == ["B", "C", "A"] and rows(other)[0]["attempt_no"] == 2
    assert [c["awb"] for c in rows(other, who="free")] == ["B", "C"]
    assert [c["awb"] for c in rows(desk, who="mine")] == ["A"] and rows(other, who="mine") == []


def test_the_filter_for_waiting_customers(desk, ctx, make_chat, world):
    waits, quiet = make_chat(ctx, awb="WAITS"), make_chat(ctx, awb="QUIET")
    for cid in (waits, quiet):
        world.customer(cid, "hello")
    desk.take(quiet)
    desk.say(quiet, "Hello.")
    assert [c["awb"] for c in rows(desk, who="waits")] == ["WAITS"]


# ---- H13: right advice
def test_nothing_was_ever_sent(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.write(cid, result=WriteResult("unknown"))
    world.sql("UPDATE tms_write SET state = 'cancelled', error_code = 'gave_up'")
    to_desk(ctx, cid, "write_unknown")
    card = desk.view(cid)["card"]
    assert "never sent" in card["why"] and "Check with the courier" not in card["next"] and "book" in card["next"]
    assert any("not sent" in line for line in card["not_done"])


@pytest.mark.parametrize("state, code, word", [("cancelled", "ndr_closed", "closed"), ("rejected", "NOT_FOUND", "not know")])
def test_a_closed_or_unknown_parcel_is_not_booked_again(desk, ctx, make_chat, world, state, code, word):
    cid = make_chat(ctx)
    world.write(cid, result=WriteResult("rejected", code))
    world.sql("UPDATE tms_write SET state = %s, error_code = %s", state, code)
    to_desk(ctx, cid, "write_rejected")
    card = desk.view(cid)["card"]
    assert word in card["why"] and "book again" not in card["next"] and "then book" not in card["next"]


def test_no_reply_is_only_said_when_it_is_true(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "no_reply")
    card = desk.view(cid)["card"]
    assert "reminder" not in card["why"] and "desk phone" not in card["next"] and "not kept here" in card["next"]
    world.sql("UPDATE conversation SET reminder_sent_at = now()")
    assert "even after the reminder" in desk.view(cid)["card"]["why"]
    world.customer(cid, "hello?")
    assert desk.view(cid)["card"]["why"] == "The customer wrote and got no answer."


# ---- H16: the words for the customer are ready, and nothing is sent by itself
@pytest.mark.parametrize(
    "op, payload, words",
    [
        ("reattempt", {"date": "2026-12-24", "slot": "evening"}, "Thursday 24 December"),
        ("payment_mode", {}, "https://"),
        ("rto", {"reason": "customer_refused"}, "return"),
    ],
)
def test_the_answer_of_a_booking_holds_the_words(desk, ctx, make_chat, world, op, payload, words):
    cid = make_chat(ctx)
    desk.take(cid)
    before = len(desk.view(cid)["messages"])
    done = desk.chat(cid, "actions", {"op": op, "payload": payload, "agreed": True}).json()
    assert done["state"] == "succeeded" and words in done["tell"]
    view = desk.view(cid)
    assert view["untold"]["text"] == done["tell"] and len(view["messages"]) == before
    desk.say(cid, done["tell"])
    assert desk.view(cid)["untold"] is None


def test_no_words_are_offered_while_a_stop_may_be_open(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    world.sql("UPDATE conversation SET stop_check = true")
    world.write(cid, by="operator:Fatima")
    assert desk.view(cid)["untold"] is None


# ---- H26: what the reader knew
def test_the_card_shows_the_words_and_the_guesses(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.reading(
        cid, text="xyzzy tomorrow evening", status="unsure", acts=[], why="readers_disagree",
        signals=Jsonb({"rules_act": "request_slot", "clf_act": "off_topic", "rules_day": "TOMORROW", "rules_slot": "evening"}),
    )  # fmt: skip
    ctx.chat.start(cid)  # the bot speaks last
    to_desk(ctx, cid, "unclear")
    row, card = only(desk), desk.view(cid)["card"]
    assert row["last_text"] == "xyzzy tomorrow evening" and row["last_from_customer"] and not row["waits"]
    assert card["heard"] == {
        "text": "xyzzy tomorrow evening", "why": "The two readers disagree.", "guesses": ["request_slot", "off_topic"],
        "day": "TOMORROW", "slot": "evening",
    }  # fmt: skip
    assert row["guesses"] == ["request_slot", "off_topic"]


@pytest.mark.parametrize(
    "why, rules, said",
    [
        ("stop_hint", "unclear", "weak hint"),
        ("stop_hint", "opt_out", "one of the two readers"),
        ("too_long", None, "too long"),
        ("unreadable", "unclear", "cannot read"),
    ],
)
def test_the_card_says_why_the_bot_stopped(desk, ctx, make_chat, world, why, rules, said):
    cid = make_chat(ctx)
    signals = Jsonb({"rules_act": rules, "clf_act": "unclear"} if rules else {})
    world.reading(cid, text="something", status="pause", acts=[], why=why, signals=signals)
    world.customer(cid, "hello?")  # the message to look at is the one before
    to_desk(ctx, cid, "stop_check")
    assert said in desk.view(cid)["card"]["heard"]["why"].lower()


def test_a_clear_message_needs_no_guess(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.reading(cid, text="talk to a person", acts=["ask_human"])
    to_desk(ctx, cid, "asked_human")
    assert desk.view(cid)["card"]["heard"] == {"text": "talk to a person", "why": None, "guesses": [], "day": None, "slot": None}


# ---- H41
@pytest.mark.parametrize("text", ["Take it today and we give you 10% off.", "You will get a refund", "free delivery for you", "आपको छूट मिलेगी", "உங்களுக்கு தள்ளுபடி", "discount denge"])
def test_a_promise_needs_a_second_click(desk, ctx, make_chat, world, text):
    cid = make_chat(ctx)
    desk.take(cid)
    first = desk.say(cid, text)
    assert first.status_code == 200 and first.json()["ok"] is False and "Are you sure?" in first.json()["ask"]
    assert not [m for m in desk.view(cid)["messages"] if m["from"] == "operator"]
    assert desk.chat(cid, "messages", {"text": text, "sure": True}).json()["ok"] is True


@pytest.mark.parametrize("text", ["We will deliver tomorrow evening.", "Our office is closed", "Feel free to write here", "The driver is off today"])
def test_an_ordinary_sentence_does_not(desk, ctx, make_chat, text):
    cid = make_chat(ctx)
    desk.take(cid)
    assert desk.say(cid, text).json()["ok"] is True


# ---- H17: a failed restart
def test_a_failed_restart_opens_a_case(desk, ctx, make_chat, world, monkeypatch):
    cid = make_chat(ctx)
    desk.take(cid)

    def broken(_):
        raise RuntimeError("no")

    monkeypatch.setattr(ctx.chat, "resume", broken)
    assert "could not restart" in desk.chat(cid, "handback").json()["warning"]
    assert only(desk)["desk_reason"] == "bot_failed"


# ---- H33 (a): what happened
def test_close_and_hand_back_ask_what_happened(desk, ctx, make_chat, world):
    for action, kind in (("close", "closed"), ("handback", "handed_back")):
        cid = make_chat(ctx)
        to_desk(ctx, cid, "stop_check")
        desk.take(cid)
        for wrong in (None, "something"):
            assert desk.chat(cid, action, {"happened": wrong}).status_code == 422
        assert desk.chat(cid, action, {"happened": "not_stop"}).status_code == 200
        said = world.sql("SELECT kind, detail FROM event WHERE conversation_id = %s AND kind IN ('closed','handed_back')", cid)
        assert [(e["kind"], e["detail"]["happened"]) for e in said] == [(kind, "not_stop")]


def test_a_customer_message_can_be_marked(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.reading(cid, sample_prob=1e-9, status="pause", acts=[])
    assert desk.post(f"/conversations/{cid}/flag", {"seq": 1}).status_code == 200
    assert desk.get("/readings").json()["readings"][0]["flagged"]


# ---- H31, H34: honest numbers
def numbers(desk) -> dict:
    data = desk.get("/metrics").json()
    return {i["key"]: i for part in ("outcomes", "desk", "costs", "reader") for i in data[part]}


def test_an_honest_not_sure_is_not_a_wrong_action(desk, ctx, make_chat, world, clock):
    cid, checked = make_chat(ctx), dict(label_at=clock.now(), sample_prob=1.0)
    world.reading(cid, status="unsure", acts=[], label_act="request_slot", reader_right=0, **checked)
    n = numbers(desk)
    assert (n["wrong"]["value"], n["needless"]["value"], n["needless"]["level"]) == (0, 100, None)
    world.reading(cid, label_act="deny", reader_right=0, **checked)
    n = numbers(desk)
    assert (n["wrong"]["value"], n["needless"]["value"]) == (50, 50)


def test_a_flagged_message_does_not_change_the_estimate(desk, ctx, make_chat, world, clock):
    cid, checked = make_chat(ctx), dict(label_at=clock.now(), sample_prob=0.1)
    world.reading(cid, label_act="request_slot", reader_right=1, **checked)
    world.reading(cid, label_act="deny", reader_right=0, **checked)
    before = numbers(desk)["wrong"]["value"]
    assert before == 50 and desk.post(f"/conversations/{cid}/flag", {"seq": 2}).status_code == 200
    n = numbers(desk)["wrong"]
    assert n["value"] == 0 and "1 more marked by the desk" in n["counts"]


def test_the_page_shows_who_still_waits(desk, ctx, make_chat, clock):
    chats = [make_chat(ctx) for _ in range(11)]
    for cid in chats:
        to_desk(ctx, cid, "unclear")
    clock.advance(minutes=30)
    for cid in chats[:3]:
        desk.take(cid)
    clock.advance(minutes=10)
    for cid in chats[:3]:
        assert desk.chat(cid, "close").status_code == 200
    n = numbers(desk)
    assert n["desk_waiting"]["value"] == 8 and "40 min" in n["desk_waiting"]["counts"]
    assert n["desk_taken"]["value"] == 30 and n["desk_closed"]["value"] == 40
    assert "8 cases still open" in n["resolve_median"]["counts"]


def test_two_days_on_the_clock_are_not_two_days_of_work(app, desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    ctx.chat.start(cid)
    to_desk(ctx, cid, "unclear")
    desk.take(cid)
    clock.advance(minutes=4)
    desk.say(cid, "Hello.")
    clock.advance(days=2)
    world.write(cid, payload={"date": "2026-12-26", "slot": "evening"}, by="operator:Fatima")
    again = Desk(app, "Fatima", "test-password")  # a login lasts 12 hours
    assert numbers(again)["cost_with_desk"]["value"] == pytest.approx(0.82 + 30 * 12 / 5)


# ---- H32
def test_the_answer_of_the_reader_is_hidden_until_somebody_has_chosen(desk, ctx, make_chat, world):
    message = world.reading(make_chat(ctx), sample_prob=1.0)
    (row,) = desk.get("/readings").json()["readings"]
    assert not {"status", "acts", "day", "slot"} & set(row)
    done = desk.post(f"/readings/{message}/label", {"act": "deny"}).json()
    assert done["right"] is False and done["read_as"] == {"act": "request_slot", "day": None, "slot": None}
    assert world.sql("SELECT label_blind FROM message_reading")[0]["label_blind"] == 1


def test_the_age_of_a_case_is_not_its_newest_reason(desk, ctx, make_chat, clock):
    cid = make_chat(ctx)
    to_desk(ctx, cid, "unclear")
    clock.advance(minutes=30)
    to_desk(ctx, cid, "asked_human")
    since = only(desk)["since"]
    assert datetime.fromisoformat(since) == clock.now() - timedelta(minutes=30)
