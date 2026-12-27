"""The desk with the real bot and reader behind it: handing back, ready words and what the card shows
(reviews/handoff_review.md, steps 4 to 8). All messages are invented."""

import pytest

from core import calls, conversations
from tests.console.conftest import Desk

LANGS = ("en", "hi", "hinglish", "ta", "tanglish")


@pytest.fixture
def fatima(world):
    return Desk(world[1].app, "Fatima", "test-password")


def bot_said(c) -> list[str]:
    with c.ctx.db.tx() as conn:
        rows = conn.execute(
            "SELECT body FROM message WHERE conversation_id = %s AND sender = 'bot' ORDER BY seq", (c.cid,)
        )
        return [r["body"] for r in rows]


def booked(c) -> int:
    return [e for e, _ in c.wrote()].count("REATTEMPT_SCHEDULED")


# ---- H25
def test_a_chat_handed_back_gets_one_fresh_list(customer, fatima):
    c = customer()
    c.say("talk to a person")
    fatima.take(c.cid)
    before = bot_said(c)
    assert fatima.chat(c.cid, "handback").json() == {"ok": True}
    new = bot_said(c)[len(before) :]
    assert len(new) == 1 and "1." in new[0]
    c.say("1", "yes")
    assert booked(c) == 1 and c.row["phase"] == "BOOKED"


def test_after_a_possible_stop_the_bot_stays_silent(customer, fatima):
    c = customer()
    c.say("no more please")
    assert c.row["desk_reason"] == "stop_check"
    fatima.take(c.cid)
    before = bot_said(c)
    assert fatima.chat(c.cid, "handback").status_code == 200 and bot_said(c) == before


# ---- H12
def test_an_unconfirmed_booking_stays_at_the_desk(customer, fatima):
    c = customer()
    c.tms.fail("wrong_values", on="reattempt", times=1)
    c.say("tomorrow evening", "yes")
    c.wait(12)
    assert c.row["desk_reason"] == "write_unknown"
    fatima.take(c.cid)
    for action in ("handback", "close"):
        r = fatima.chat(c.cid, action)
        assert r.status_code == 409 and "Check it with the courier first" in r.json()["detail"]
    assert c.row["desk_reason"] == "write_unknown" and c.row["owner"] == "human:Fatima"


# ---- H16: the bot's own words, in the customer's language
@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(
    "op, payload",
    [
        ("reattempt", {"date": "2026-12-24", "slot": "evening"}),
        ("rto", {"reason": "customer_refused"}),
        ("address", {"line1": "9 New Road", "landmark": "temple", "pincode": "411001"}),
        ("payment_mode", {}),
    ],
)
def test_the_operator_gets_the_words_the_bot_would_use(customer, fatima, lang, op, payload):
    c, d = customer(lang=lang), customer(lang=lang)
    fatima.take(c.cid)
    before = bot_said(c)
    done = fatima.chat(c.cid, "actions", {"op": op, "payload": payload, "agreed": True}).json()
    assert done["state"] == "succeeded" and done["tell"] and "{" not in done["tell"]
    assert bot_said(c) == before, "nothing is sent by itself"
    if op == "reattempt":
        assert done["tell"] in d.say("tomorrow evening", "yes")
    if op == "payment_mode":
        assert "https://" in done["tell"]


def test_the_words_are_there_when_a_change_settles_later(customer, fatima):
    c = customer()
    c.tms.fail("lose_request", on="reattempt", times=9)
    fatima.take(c.cid)
    body = {"op": "reattempt", "payload": {"date": "2026-12-24", "slot": "evening"}, "agreed": True}
    done = fatima.chat(c.cid, "actions", body).json()
    assert done["state"] == "unknown" and done["tell"] is None and fatima.view(c.cid)["untold"] is None
    c.tms.heal()
    c.wait(5)
    assert booked(c) == 1 and "Thursday 24 December" in fatima.view(c.cid)["untold"]["text"]


# ---- H26
def test_the_card_shows_what_the_reader_knew(customer, fatima):
    c = customer()
    c.say("xyzzy blah", "xyzzy blah", "xyzzy blah")
    heard = fatima.view(c.cid)["card"]["heard"]
    assert c.row["desk_reason"] == "unclear" and heard["text"] == "xyzzy blah" and heard["why"]


def test_the_card_shows_why_the_bot_went_silent(customer, fatima):
    c = customer()
    c.say("no more please")
    card = fatima.view(c.cid)["card"]
    assert card["heard"]["text"] == "no more please" and card["heard"]["why"]


def test_the_card_says_when_the_script_cannot_be_read(customer, fatima):
    c = customer()
    c.say("నాకు ఈ పార్సెల్ వద్దు")
    view = fatima.view(c.cid)
    assert view["card"]["why"] == "Written in a language the bot cannot read." and view["chat"]["unreadable"]
    assert view["card"]["heard"]["guesses"] == []


# ---- H6: a report is seen whoever has the chat
def test_a_report_during_a_pause_or_with_an_operator_is_added(customer, fatima):
    paused, taken = customer(), customer()
    paused.say("no more please", "the delivery boy hit me")
    view = fatima.view(paused.cid)
    assert view["chat"]["desk_reason"] == "stop_check" and view["card"]["also"] == ["serious"]
    taken.say("talk to a person")
    fatima.take(taken.cid)
    taken.say("the delivery boy hit me")
    card = fatima.view(taken.cid)["card"]
    assert taken.row["desk_reason"] == "serious" and "danger" in card["why"] and card["also"] == ["asked_human"]


# ---- H8: a call nobody answered while a change was open
def test_a_missed_call_during_a_change_is_not_lost(customer, real_ctx):
    c = customer()
    c.tms.fail("lose_request", on="reattempt", times=9)
    c.say("tomorrow evening", "yes")
    assert c.row["phase"] == "WRITING"
    with real_ctx.db.tx() as conn:
        calls.ring(conn, c.cid, "v=0", real_ctx.clock.now())
    real_ctx.clock.advance(minutes=1)
    with real_ctx.db.tx() as conn:
        assert conversations.watch_call(conn, c.cid, real_ctx.clock.now()) == "missed"
    c.tms.heal()
    c.wait(5)
    assert booked(c) == 1 and c.row["desk_reason"] == "asked_human"


# ---- H32: the yes to a return, an address or a payment is checked by a person, like a booking
@pytest.mark.parametrize(
    "reason, said, group",
    [
        ("CUSTOMER_REFUSED", "I don't want it", "yes_refuse_delivery"),
        ("COD_NOT_READY", "I want to pay online", "yes_pay_online"),
        ("ADDRESS_ISSUE", "flat 12, 9 new road, near city temple, 411001", "yes_fix_address"),
    ],
)
def test_a_yes_that_changes_something_is_always_checked(customer, reason, said, group):
    c = customer(reason=reason)
    c.say(said, "yes")
    with c.ctx.db.tx() as conn:
        row = conn.execute("SELECT stratum, sample_prob FROM message_reading ORDER BY created_at DESC, message_id").fetchall()
    assert c.wrote() and (group, 1.0) in [(r["stratum"], r["sample_prob"]) for r in row]
