"""Whole turns with the real chat part, a real database, and a fake reader and courier."""

import threading
import time
from datetime import datetime, timedelta

import pytest

from chat.templates import FILES
from core import conversations, dates
from core.clock import IST, Clock
from core.types import WriteResult
from fakes.reader import reading

ADDRESS = "14 example street, near water tank, 560038"
THU_EVENING = {"date": "2026-12-24", "slot": "evening"}


def test_the_opener_is_sent_once(chat):
    c = chat(start=False)
    first = c.start()
    assert first.phase == "AWAITING_CUSTOMER" and len(first.messages) == 1 and c.start().messages == []
    text = first.messages[0].text
    for part in (
        "boAt",
        "Trimmer",
        c.row["awb"][-4:],
        "could not reach you",
        "card, PIN or OTP",
        "1. Thursday 24 December",
    ):
        assert part in text
    assert c.row["awb"] not in text and c.row["first_contact_at"] and "first_contact" in c.events()


def test_two_starts_at_once_send_one_opener(chat):
    c = chat(start=False)
    threads = [threading.Thread(target=c.start) for _ in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(c.sent()) == 1


def test_book_with_a_read_back_and_a_yes(chat):
    c = chat()
    r = c.say("tomorrow evening")
    assert (r.phase, r.action_taken) == ("AWAITING_CONFIRMATION", "read_back") and c.writes() == []
    assert "Thursday 24 December, evening" in r.messages[0].text
    r = c.say("yes")
    assert r.phase == "BOOKED" and "Booked: Thursday 24 December, evening" in r.messages[0].text
    assert "₹649" in r.messages[0].text and c.writes() == [("reattempt", THU_EVENING)]
    assert (c.row["outcome"], c.row["open_question"], c.row["draft"]) == ("booked", None, {})
    assert ["read_back", "customer_yes"] == [k for k in c.events() if k in ("read_back", "customer_yes")]


def test_yes_with_nothing_open_writes_nothing(chat):
    c = chat()
    r = c.say("yes")
    assert (r.phase, r.action_taken) == ("AWAITING_CUSTOMER", "asked_again") and "1. Thursday" in r.messages[
        0
    ].text
    assert "Talk to a person" in c.say("ok").messages[0].text
    r = c.say("ok")
    assert (r.phase, c.row["desk_reason"]) == ("NEEDS_DESK", "unclear")
    assert c.writes() == [] and c.rows("SELECT 1 FROM proposal WHERE conversation_id = %s") == []


def test_yes_but_morning_reads_back_again(chat):
    c = chat()
    r = c.say("tomorrow evening", "yes, but morning")
    assert r.phase == "AWAITING_CONFIRMATION" and "morning" in r.messages[0].text and c.writes() == []
    c.say("yes")
    assert c.writes() == [("reattempt", {"date": "2026-12-24", "slot": "morning"})]


def test_evening_morning_evening_ends_as_evening_with_one_write(chat):
    c = chat()
    c.say("tomorrow evening", "tomorrow morning", "tomorrow evening", "yes")
    assert c.writes() == [("reattempt", THU_EVENING)]
    status = [
        r["status"] for r in c.rows("SELECT status FROM proposal WHERE conversation_id = %s ORDER BY version")
    ]
    assert status == ["superseded", "superseded", "committed"]


def real_time(ctx):
    """Threads need a clock that moves by itself."""
    ctx.clock = Clock()
    return ctx


@pytest.mark.parametrize("second", ["yes", "ok"])
def test_two_yes_at_once_give_one_write(chat, ctx, second):
    c = chat(start=False)
    real_time(ctx)
    c.start()
    c.say("1")
    commit, results = ctx.courier.commit, []

    def slow(*args):
        time.sleep(0.4)
        return commit(*args)

    ctx.courier.commit = slow
    threads = [threading.Thread(target=lambda t=t: results.append(c.say(t))) for t in ("yes", second)]
    threads[0].start(), time.sleep(0.1), threads[1].start()
    [t.join() for t in threads]
    assert len(c.writes()) == 1 and c.row["phase"] == "BOOKED" and len(results) == 2
    assert all("ooked" in r.messages[0].text for r in results)
    assert len(c.sent()) == (3 if second == "yes" else 4)  # the same text shares one answer


def test_the_same_message_twice_is_handled_once(chat):
    c = chat()
    one = c.say("tomorrow evening", client_id="a1")
    two = c.say("tomorrow evening", client_id="a1")
    assert two.messages == one.messages and len(c.sent("customer")) == 1 and len(c.sent()) == 2


# ---- Address and payment
def test_a_wrong_pincode_is_asked_again_and_keeps_the_rest(chat):
    c = chat(reason_code="ADDRESS_ISSUE")
    assert "house number" in c.sent()[0]["body"]
    r = c.say("14 example street, near water tank, 56003")
    assert "56003" in r.messages[0].text and c.row["open_question"]["missing"] == ["pincode"]
    r = c.say("560038")
    assert (
        r.phase == "AWAITING_CONFIRMATION"
        and "14 Example Street, near water tank, pincode 560038" in r.messages[0].text
    )
    r = c.say("yes")
    assert c.writes() == [
        ("address", {"line1": "14 Example Street", "landmark": "water tank", "pincode": "560038"})
    ]
    text = r.messages[0].text
    assert r.phase == "SLOT_OFFERED" and "not booked yet" in text and "Which delivery time" in text
    assert "Yes or No" not in text and [o["send"] for o in r.messages[0].options] == ["1", "2", "3"]


def test_a_pincode_we_do_not_serve(chat):
    c = chat(reason_code="ADDRESS_ISSUE")
    assert "do not deliver to the pincode 999999" in c.text("14 example street, near water tank, 999999")
    assert c.say("560038").phase == "AWAITING_CONFIRMATION"


def test_a_pincode_the_tms_refuses_at_the_write(chat, ctx):
    c = chat(reason_code="ADDRESS_ISSUE")
    ctx.courier.next_results = [WriteResult("rejected", "BAD_PINCODE")]
    r = c.say(ADDRESS, "yes")
    assert (r.phase, c.row["open_question"]["missing"], c.writes()) == ("COLLECTING", ["pincode"], [])
    r = c.say("560038", "yes")
    assert r.phase == "SLOT_OFFERED" and len(c.writes("address")) == 1


def test_ok_after_a_fix_books_nothing(chat):
    c = chat(reason_code="ADDRESS_ISSUE")
    r = c.say(ADDRESS, "yes", "ok")
    assert (r.phase, r.action_taken, c.writes("reattempt")) == ("SLOT_OFFERED", "asked_again", [])
    c.say("1", "yes")
    assert c.writes("reattempt") == [("reattempt", THU_EVENING)] and c.row["phase"] == "BOOKED"


def test_pay_online_says_link_sent_and_then_never_asks_for_cash(chat):
    c = chat(reason_code="COD_NOT_READY")
    r = c.say("can i pay online?", "yes")
    text = r.messages[0].text
    assert "link sent: https://pay.dellivery.example/" in text and "paid" not in text.lower()
    assert "not booked yet" in text and r.phase == "SLOT_OFFERED"
    assert "already sent" in c.text("can i pay online?") and len(c.writes("payment_mode")) == 1
    text = c.text("tomorrow evening", "yes")
    assert "₹" not in text and "phone" in text


def test_return_shows_the_parcel_and_saves_why(chat, ctx):
    ctx.reader.script["we did not order this trimmer"] = reading(acts=["refuse_delivery"])
    c = chat(reason_code="CUSTOMER_REFUSED")
    r = c.say("We did not order this trimmer")
    assert (
        "boAt Trimmer, ₹649" in r.messages[0].text and r.messages[0].text.count("?") == 1 and c.writes() == []
    )
    r = c.say("yes, correct")
    assert (r.phase, c.writes(), c.row["outcome"]) == (
        "RETURNING",
        [("rto", {"reason": "not_ordered"})],
        "returned",
    )
    c = chat(reason_code="CUSTOMER_REFUSED")
    c.say("2", "yes")
    assert c.writes() == [("rto", {"reason": "customer_refused"})]
    c = chat(reason_code="CUSTOMER_REFUSED", courier_remark="Customer says not ordered")
    c.say("2", "yes")
    assert c.writes() == [("rto", {"reason": "not_ordered"})]


# ---- The courier system fails
def test_courier_down_never_gives_a_success_message(chat, ctx):
    c = chat(reason_code="ADDRESS_ISSUE")
    ctx.courier.down = True
    r = c.say(ADDRESS)
    assert "not answering" in r.messages[0].text and c.row["phase"] == "COLLECTING"
    ctx.courier.down = False
    ctx.courier.next_results = [WriteResult("unknown")]
    r = c.say("560038", "yes")
    assert r.phase == "WRITING" and "not confirmed this yet" in r.messages[0].text
    assert "still being confirmed" in c.text("is it done?")
    assert not any("updated" in m["body"] for m in c.sent())


def test_an_unknown_write_is_told_once_when_it_settles(chat, ctx):
    c = chat()
    ctx.courier.next_results = [WriteResult("unknown")]
    c.say("tomorrow evening", "yes")
    w = c.rows("SELECT id FROM tms_write WHERE conversation_id = %s")[0]
    done = ctx.courier.settle(w["id"])
    assert "Booked: Thursday" in c.sent()[-1]["body"] and c.row["phase"] == "BOOKED"
    n = len(c.sent())
    ctx.chat.on_write_settled(c.cid, done)
    assert len(c.sent()) == n


@pytest.mark.parametrize(
    ("result", "told"),
    [
        (WriteResult("succeeded"), "Booked: Thursday"),
        (WriteResult("rejected", "BAD_DATE"), "did not accept this"),
        (WriteResult("unknown", "mismatch"), "has not confirmed your request"),
    ],
)
def test_a_settled_write_waits_for_its_turn(chat, ctx, result, told):
    """Another turn has the chat for longer than we wait. The customer hears the result after it, and once."""
    c = chat()
    ctx.courier.next_results = [WriteResult("unknown")]
    c.say("tomorrow evening", "yes")
    n = len(c.sent())
    write = c.rows("SELECT id FROM tms_write WHERE conversation_id = %s")[0]["id"]
    with ctx.chat.lease(c.cid, 0):
        ctx.courier.settle(write, result)
        assert len(c.sent()) == n
    c.wait(minutes=1)
    assert len(c.sent()) == n + 1 and told in c.sent()[-1]["body"]
    c.wait(minutes=10)
    assert len([m for m in c.sent() if told in m["body"]]) == 1


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (WriteResult("unknown", "mismatch"), "write_unknown"),
        (WriteResult("rejected", "BAD_DATE"), "write_rejected"),
    ],
)
def test_a_write_that_failed_goes_to_the_desk(chat, ctx, result, reason):
    c = chat()
    ctx.courier.next_results = [result]
    r = c.say("tomorrow evening", "yes")
    assert (r.phase, c.row["desk_reason"]) == ("NEEDS_DESK", reason) and "Booked" not in r.messages[0].text
    assert "has your message" in c.text("hello?") and c.say("hello?").messages == []


def test_the_courier_says_this_customer_opted_out(chat, ctx):
    c = chat()
    ctx.courier.next_results = [WriteResult("rejected", "OPTED_OUT")]
    r = c.say("tomorrow evening", "yes")
    assert (r.messages, r.phase, c.row["suppressed"]) == ([], "OPTED_OUT", True)


# ---- Dates
def test_a_reply_after_midnight_still_means_the_day_that_was_offered(chat, ctx):
    ctx.clock.at = datetime(2026, 12, 23, 23, 50, tzinfo=IST)
    c = chat()
    ctx.clock.advance(minutes=20)  # it is Thursday now
    r = c.say("1")
    assert "Thursday 24 December, evening" in r.messages[0].text
    assert ctx.reader.calls[-1][1]["options"][0] == {"act": "request_slot", "day": "TODAY", "slot": "evening"}
    c.say("yes")
    assert c.writes() == [("reattempt", THU_EVENING)]


def test_a_choice_whose_day_has_passed_is_explained(chat, ctx):
    c = chat()
    ctx.clock.advance(days=2)  # Friday, 10:00: Thursday is over and Friday morning has begun
    r = c.say("1")
    assert (
        r.phase == "COLLECTING"
        and "already passed" in r.messages[0].text
        and "24 December" not in r.messages[0].text
    )
    r = c.say("1")
    assert r.phase == "AWAITING_CONFIRMATION" and c.writes() == []


def test_a_late_yes_does_not_book_a_slot_that_has_passed(chat, ctx):
    c = chat()
    c.say("tomorrow evening")
    ctx.clock.advance(days=3)
    r = c.say("yes")
    assert r.phase == "COLLECTING" and "passed" in r.messages[0].text and c.writes() == []


def test_every_offered_slot_can_be_booked_at_any_hour(chat, ctx):
    for hour in range(0, 24 * 7, 5):
        ctx.clock.at = datetime(2026, 12, 21, tzinfo=IST) + timedelta(hours=hour)
        c = chat()
        r = c.say("1", "yes")
        day = c.writes("reattempt")[0][1]
        assert r.phase == "BOOKED"
        assert dates.check(datetime.fromisoformat(day["date"]).date(), day["slot"], ctx.clock.now()) is None


# ---- Language and brand
def test_an_unknown_language_gets_two_and_then_the_customers_own(chat):
    c = chat(preferred_language=None)
    body = c.sent()[0]["body"]
    assert "could not reach you" in body and "संपर्क नहीं" in body
    assert "24 December" in body and "24 दिसंबर" in body
    r = c.say("kal shaam")
    assert "Kya ise book kar dein?" in r.messages[0].text and c.row["language"] == "hinglish"
    tamil = chat(preferred_language=None, address={"city": "Chennai"})
    assert "முடியவில்லை" in tamil.sent()[0]["body"]


@pytest.mark.parametrize(
    ("lang", "slot", "yes"),
    [("hi", "परसों शाम", "हाँ, सही है"), ("ta", "நாளை மாலை", "ஆம், சரி"), ("en", "kal shaam", "haan sahi hai")],
)
def test_booking_in_other_languages(chat, lang, slot, yes):
    c = chat(preferred_language=lang)
    assert FILES[lang].TEXT["safety"] in c.sent()[0]["body"]
    c.say(slot)
    assert c.say(yes).phase == "BOOKED" and len(c.writes()) == 1


def test_a_brand_can_hide_the_item(chat):
    c = chat(brand="Bombay Shaving Co", reason_code="CUSTOMER_REFUSED")
    assert "Trimmer" not in c.sent()[0]["body"] and "Trimmer" not in c.text("2")


def test_typing_the_words_of_a_choice_picks_it(chat, ctx):
    c = chat(reason_code="CUSTOMER_REFUSED", preferred_language="hi")
    c.say("मुझे यह चाहिए।")
    assert ctx.reader.calls[-1][0] == "1" and c.row["phase"] == "COLLECTING"
    assert c.sent("customer")[0]["body"] == "मुझे यह चाहिए।"


def test_odd_characters_do_not_break_a_turn(chat):
    c = chat()
    for text in ("", "\x00", "\ud800 hi", "x" * 4000, "{amount} %s 😀"):
        c.say(text)
    assert max(len(m["body"]) for m in c.sent("customer")) == 4000


# ---- One turn at a time
def test_a_waiting_turn_reads_again_when_the_question_changed(chat, ctx):
    c = chat(start=False)
    real_time(ctx)
    c.start()
    with conversations.lease(ctx.db, ctx.clock, c.cid, "someone", wait_s=0):
        results = []
        t = threading.Thread(target=lambda: results.append(c.say("evening")))
        t.start(), time.sleep(0.3)
        with ctx.db.tx() as conn:  # the other turn asked for a time on that day
            day = dates.next_slots(ctx.clock.now(), 1)[0][0].isoformat()
            q = {"kind": "slot", "date": day, "options": []}
            conversations.update(conn, c.cid, open_question=q)
    t.join()
    asked = [call[1]["kind"] for call in ctx.reader.calls]
    assert asked == ["choice", "slot"] and results[0].phase == "AWAITING_CONFIRMATION"
    assert len(c.rows("SELECT 1 FROM message_reading WHERE conversation_id = %s")) == 1


def test_a_chat_that_stays_busy_gets_a_short_answer(chat, ctx):
    c = chat()
    with conversations.lease(ctx.db, ctx.clock, c.cid, "someone", wait_s=0, hold_s=1000):
        r = c.say("tomorrow evening", deadline=time.monotonic() + 0.3)
    assert "still working" in r.messages[0].text and c.row["phase"] == "AWAITING_CUSTOMER"


def test_takeover_during_a_turn_drops_the_draft(chat, ctx):
    c = chat(reason_code="ADDRESS_ISSUE")
    check = ctx.courier.check_pincode

    def slow(*args):
        assert c.take()
        return check(*args)

    ctx.courier.check_pincode = slow
    r = c.say(ADDRESS)
    assert r.messages == [] and len(c.sent()) == 1 and c.row["owner"] == "human:Fatima"
    assert c.rows("SELECT 1 FROM proposal WHERE conversation_id = %s") == []


def test_takeover_during_a_write_finishes_it_without_a_message(chat, ctx):
    c = chat()
    c.say("tomorrow evening")
    settle = ctx.courier._settle

    def slow(*args):
        c.take()
        return settle(*args)

    ctx.courier._settle = slow
    r = c.say("yes")
    assert r.messages == [] and c.row["outcome"] == "booked" and len(c.writes()) == 1


# ---- What is saved for each message
def test_one_reading_per_message_without_text(chat):
    c = chat()
    c.say("tomorrow evening", "yes", "hmm")
    rows = c.rows(
        "SELECT * FROM message_reading WHERE conversation_id = %s ORDER BY created_at, text_length DESC"
    )
    assert len(rows) == 3 and "tomorrow evening" not in str(rows)
    by_kind = {r["asked_kind"]: r for r in rows}
    assert by_kind["choice"]["action_taken"] == "read_back" and by_kind["choice"]["text_length"] == 16
    assert (by_kind["confirm"]["asked_act"], by_kind["confirm"]["acts"]) == ("request_slot", ["confirm"])
    assert (by_kind["choice"]["stratum"], by_kind["choice"]["sample_prob"]) == ("booking", 1.0)


@pytest.mark.parametrize(
    ("r", "text", "stratum", "chance"),
    [
        (reading("pause"), "x", "pause", 1.0),
        (reading(acts=["off_topic"]), "please stop it now", "stop_word", 1.0),
        (reading(acts=["off_topic"]), "அனுப்பாதீங்க", "stop_word", 1.0),
        (reading("unsure"), "x", "unsure", 0.25),
        (reading(acts=["off_topic"], signals={"clf_act": "off_topic", "rules_act": "unclear"}), "x", "classifier_alone", 0.25),
        (reading(acts=["off_topic"], signals={"clf_act": "off_topic", "rules_act": "off_topic"}), "x", "rest", 0.1),
    ],
)  # fmt: skip
def test_the_chance_that_a_person_checks_a_message(chat, ctx, r, text, stratum, chance):
    c = chat()
    ctx.reader.script[text] = r
    c.say(text)
    row = c.rows("SELECT stratum, sample_prob FROM message_reading WHERE conversation_id = %s")[0]
    assert (row["stratum"], round(row["sample_prob"], 2)) == (stratum, chance)


# ---- The courier part's `refused` codes
def refuse(ctx, monkeypatch, code):
    monkeypatch.setattr(ctx.courier, "commit", lambda *args: WriteResult("refused", code))


def test_a_parcel_booked_elsewhere_since_the_read_back(chat, ctx, monkeypatch):
    c = chat()
    c.say("tomorrow evening")
    ctx.courier._apply(c.row["awb"], "reattempt", {"date": "2026-12-25", "slot": "morning"}, ctx.clock.now())
    refuse(ctx, monkeypatch, "already_booked")
    r = c.say("yes")
    assert (
        r.phase == "BOOKED"
        and r.messages[0].text == "Your delivery is booked for Friday 25 December, morning."
    )
    assert c.row["current_proposal_id"] is None and c.wait(days=1) == 0


@pytest.mark.parametrize("code", ["already_booked", "ndr_closed", "write_open", "bad_payload", "a_new_code"])
def test_any_other_refusal_goes_to_a_person_and_claims_nothing(chat, ctx, monkeypatch, code):
    c = chat()
    c.say("tomorrow evening")
    refuse(ctx, monkeypatch, code)
    r = c.say("yes")
    assert (r.phase, c.row["desk_reason"]) == ("NEEDS_DESK", "write_rejected")
    assert "nothing was changed" in r.messages[0].text and "Booked" not in r.messages[0].text


@pytest.mark.parametrize("code", ["slot_started", "sunday", "too_late", "past", "bad_slot"])
def test_a_slot_that_became_illegal_is_explained(chat, ctx, monkeypatch, code):
    c = chat()
    c.say("tomorrow evening")
    refuse(ctx, monkeypatch, code)
    r = c.say("yes")
    assert r.phase == "COLLECTING" and "1. " in r.messages[0].text and c.row["current_proposal_id"] is None
