"""Nothing important is dropped in a chat, serious reports reach a person at once, and ordinary short answers do not
go to the desk (reviews/handoff_review.md, steps 1 to 4). All messages are invented."""

import pytest

ADDRESS, REFUSED, NO_CASH = "ADDRESS_ISSUE", "CUSTOMER_REFUSED", "COD_NOT_READY"
PERSON = "Talk to a person"


def desk(c):
    return c.row["phase"], c.row["desk_reason"]


def booked(c):
    return [e for e, _ in c.wrote()].count("REATTEMPT_SCHEDULED")


# ---- H1 and H19, up to the courier system
@pytest.mark.parametrize("said", ["why return", "is it free to return?", "yes I will take it", "cancel the return"])
def test_a_question_never_records_a_return(customer, said):
    c = customer(reason=REFUSED)
    c.say("I don't want it", said)
    assert c.wrote() == []


def test_a_condition_is_not_lost(customer):
    c = customer()
    c.say("tomorrow evening", "yes but after 8 pm")
    assert c.wrote() == []


# ---- H2: after a recorded return
@pytest.mark.parametrize(
    "said",
    ["dont return it, I want it", "cancel the return", "I never asked for a return", "why did you return it, call me", "wapas mat karo",
     "रिटर्न कैंसल करो", "ரிட்டர்ன் வேண்டாம்", "return pannadhinga", "when do I get my refund"],
)  # fmt: skip
def test_a_protest_after_a_return_goes_to_the_desk(customer, said):
    c = customer(reason=REFUSED)
    c.say("I don't want it", "yes")
    assert c.row["phase"] == "RETURNING"
    heard = c.say(said)
    if c.row["desk_reason"] != "stop_check":  # a possible STOP stays silent
        assert desk(c) == ("NEEDS_DESK", "change_after_booking") and heard


@pytest.mark.parametrize("said", ["thanks", "ok", "ok thank you", "hello", "👍", "I don't want it", "return it", "where is my parcel"])
def test_small_talk_after_a_return_needs_nobody(customer, said):
    c = customer(reason=REFUSED)
    c.say("I don't want it", "yes")
    assert c.say(said) and c.row["phase"] == "RETURNING"


# ---- H18: after the booked slot
@pytest.mark.parametrize("said", ["nobody came yesterday", "where is my parcel?", "when will it come", "kal koi nahi aaya"])
def test_a_problem_after_the_slot_goes_to_the_desk(customer, said):
    c = customer()
    c.say("tomorrow evening", "yes")
    c.wait(2 * 24 * 60)
    heard = c.say(said)
    assert desk(c) == ("NEEDS_DESK", "change_after_booking")
    assert "is booked for" not in heard and ("Our team" in heard or "Hamari team" in heard)


def test_before_the_slot_the_bot_still_names_it(customer):
    c = customer()
    c.say("tomorrow evening", "yes")
    assert "Thursday 24 December, evening" in c.say("when will it come?") and c.row["phase"] == "BOOKED"


def test_thanks_after_the_slot_needs_nobody(customer):
    c = customer()
    c.say("tomorrow evening", "yes")
    c.wait(2 * 24 * 60)
    heard = c.say("thank you")
    assert "welcome" in heard and "is booked for" not in heard and c.row["phase"] == "BOOKED"


# ---- H8: a person asked for while a change is being confirmed
@pytest.mark.parametrize("said, reason", [("let me talk to a person", "asked_human"), ("the driver hit me", "serious")])
def test_a_person_asked_for_during_an_open_change_is_remembered(customer, said, reason):
    c = customer()
    c.say("tomorrow evening")
    c.tms.fail("lose_request", on="write", times=None)
    c.say("yes")
    assert c.row["phase"] == "WRITING" and "still being confirmed" in c.say(said)
    c.tms.heal()
    c.wait(3)
    assert booked(c) == 1 and desk(c) == ("NEEDS_DESK", reason)


# ---- H9: going in circles
@pytest.mark.parametrize("said", ["hello", "where is my parcel", "give me a discount"])
def test_the_same_answer_three_times_goes_to_the_desk(customer, said):
    c = customer()
    assert PERSON not in c.say(said)
    assert PERSON in c.say(said) and c.row["phase"] != "NEEDS_DESK"
    assert "Our team" in c.say(said) and desk(c) == ("NEEDS_DESK", "unclear")


def test_the_last_line_of_the_second_menu_reaches_a_person(customer):
    c = customer()
    c.say("hello", "hello")
    last = max(int(x.split(".")[0]) for x in c.heard.splitlines() if x[:2] in {f"{n}." for n in range(1, 10)})
    c.say(str(last))
    assert desk(c) == ("NEEDS_DESK", "asked_human")


def test_a_pincode_that_never_works_goes_to_the_desk(customer):
    c = customer(reason=ADDRESS)
    c.say("14 Lake Road, near SBI, 999999")
    for _ in range(7):
        c.say("999999")
    assert c.row["phase"] == "NEEDS_DESK"


def test_a_slot_and_no_again_and_again_goes_to_the_desk(customer):
    c = customer()
    for _ in range(4):
        c.say("friday morning", "no")
    assert desk(c) == ("NEEDS_DESK", "unclear") and c.wrote() == []


def test_an_address_in_parts_and_a_slot_stay_with_the_bot(customer):
    c = customer(reason=ADDRESS)
    c.say("hello", "12 MG Road", "near the old post office", "411001", "yes")
    c.say("hello", "friday", "morning", "no", "tomorrow", "evening", "yes")
    assert [e for e, _ in c.wrote()] == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"] and c.row["phase"] == "BOOKED"


def test_thanks_again_and_again_after_a_booking_needs_nobody(customer):
    c = customer()
    c.say("tomorrow evening", "yes", *["thanks", "ok"] * 6)
    assert c.row["phase"] == "BOOKED"


def test_the_same_question_after_a_booking_reaches_a_person(customer):
    c = customer()
    c.say("tomorrow evening", "yes", *["I want to know something"] * 3)
    assert c.row["phase"] == "NEEDS_DESK"


# ---- H14: a person asked for after a refused change
def test_a_person_asked_for_after_a_refused_change_is_not_forgotten(customer):
    c = customer()
    c.tms.fail("refuse", on="reattempt")
    c.say("tomorrow evening", "yes")
    assert desk(c) == ("NEEDS_DESK", "write_rejected")
    assert "Our team will reply" in c.say("I want to talk to a person")
    assert "Shall I book it?" in c.say("friday morning") and c.row["desk_reason"] == "asked_human"
    assert "Our team will reply" in c.say("yes")  # booked, and the person still comes
    assert desk(c) == ("NEEDS_DESK", "asked_human") and booked(c) == 1


# ---- The bot helps who waits for a person, and the desk keeps the case
def cases(c):
    with c.ctx.db.tx() as conn:
        return conn.execute("SELECT count(*) AS n FROM handoff WHERE closed_at IS NULL").fetchone()["n"]


def test_who_waits_for_a_person_may_still_book(customer):
    c = customer()
    c.say("talk to a person")
    assert "Shall I book it?" in c.say("tomorrow evening") and cases(c) == 1 and c.wrote() == []
    c.say("yes")
    assert booked(c) == 1 and cases(c) == 1 and desk(c) == ("NEEDS_DESK", "asked_human")
    assert "Shall I book it?" not in c.say("friday morning") and booked(c) == 1  # a second change needs a person


def test_who_waits_for_a_person_hears_nothing_about_small_talk(customer):
    c = customer()
    c.say("talk to a person")
    c.say("hello")
    assert c.say("ok") == "" and c.say("yes") == "" and c.wrote() == []


def test_an_address_from_who_waits_for_a_person_goes_on_to_a_slot(customer):
    c = customer(reason=ADDRESS)
    c.say("talk to a person", "14 Lake Road, near SBI, 560038", "yes")
    assert [e for e, _ in c.wrote()] == ["ADDRESS_UPDATED"] and cases(c) == 1
    c.say("tomorrow evening", "yes")
    assert booked(c) == 1 and cases(c) == 1


# ---- H6: serious reports
SERIOUS = [
    "your rider misbehaved with our neighbour", "the delivery man threatened me", "the driver hit me",
    "the delivery boy asked me for my OTP", "this is a fraud company, I will go to the police",
    "I will take legal action against you", "the box was open and items were missing", "money was deducted twice",
]  # fmt: skip


@pytest.mark.parametrize("said", SERIOUS)
def test_a_serious_report_reaches_a_person_at_once(customer, said):
    c = customer()
    assert "Our team will reply to you here." in c.say(said) and desk(c) == ("NEEDS_DESK", "serious")


@pytest.mark.parametrize("before", [("tomorrow evening", "yes"), ("tomorrow evening",)])
def test_a_serious_report_counts_in_every_state(customer, before):
    c = customer()
    c.say(*before, "the driver hit me")
    assert desk(c) == ("NEEDS_DESK", "serious")


def test_a_serious_report_at_the_desk_only_raises_the_reason(customer):
    c = customer()
    c.say("I want to talk to a person", "hello?")
    c.say("the driver hit me")
    assert desk(c) == ("NEEDS_DESK", "serious") and c.heard == ""


def test_a_stop_comes_before_a_serious_report(customer):
    c = customer()
    assert c.say("STOP, your driver hit me") == "" and desk(c) == ("NEEDS_DESK", "stop_check")


@pytest.mark.parametrize("said", ["is this a scam", "is this real?", "are you a fraud?", "kya ye fraud hai?"])
def test_asking_if_this_is_real_never_closes_the_chat(customer, said):
    c = customer()
    heard = c.say(said)
    assert c.row["phase"] not in ("CLOSED_POLITELY", "NEEDS_DESK") and "1. " in heard
    assert PERSON in heard or "insaan se baat" in heard


def test_an_insult_is_not_a_serious_report(customer):
    c = customer()
    c.say("you idiots")
    assert c.row["desk_reason"] != "serious"


# ---- H20: a third try
def test_ok_and_ok_do_not_need_a_person(customer):
    c = customer()
    c.say("ok")
    assert PERSON in c.say("ok") and c.row["phase"] != "NEEDS_DESK"
    assert "Our team" in c.say("ok") and desk(c) == ("NEEDS_DESK", "unclear")


def test_the_menu_stays_open_after_the_third_miss(customer):
    c = customer()
    c.say("ok", "ok", "ok")
    assert "Shall I book it?" in c.say("1") and c.row["phase"] == "AWAITING_CONFIRMATION"
    c.say("yes")
    assert booked(c) == 1


@pytest.mark.parametrize("yes", ["go ahead", "book it", "please do", "kar do", "yes. thank you so much"])
def test_ordinary_words_for_yes_book_once(customer, yes):
    c = customer()
    c.say("friday morning", yes)
    assert booked(c) == 1


@pytest.mark.parametrize("no", ["do not go ahead", "go ahead?", "don't book it", "book it?"])
def test_the_same_words_with_not_or_a_question_do_not(customer, no):
    c = customer()
    c.say("friday morning", no)
    assert c.wrote() == []


def test_an_old_one_never_returns_a_parcel(customer):
    c = customer(reason=REFUSED)
    c.say("2", "1", "1")
    assert PERSON in c.heard and "Reply Yes or No." in c.heard
    c.say("1")
    assert c.wrote() == [] and desk(c) == ("NEEDS_DESK", "asked_human")


# ---- H24: a late yes
def test_a_late_yes_is_asked_once_more(customer):
    c = customer()
    c.say("tomorrow evening")
    c.wait(95)
    assert desk(c) == ("NEEDS_DESK", "no_reply")
    assert "Thursday 24 December, evening" in c.say("yes") and c.wrote() == []
    c.say("yes")
    assert c.wrote() == [("REATTEMPT_SCHEDULED", "2026-12-24 evening")]


def test_a_late_yes_to_a_slot_that_has_passed_gets_new_slots(customer):
    c = customer()
    c.say("tomorrow evening")
    c.wait(2 * 24 * 60)
    heard = c.say("yes").split("That time has already passed.")[1]  # what came before it was the reminder
    assert "1. " in heard and "Shall I book it?" not in heard and c.wrote() == []


def test_a_late_no_changes_nothing(customer):
    c = customer()
    c.say("tomorrow evening")
    c.wait(95)
    assert "not changed anything" in c.say("no")
    c.say("yes")
    assert c.wrote() == []


# ---- H23: a script we cannot read
@pytest.mark.parametrize("said", ["నాకు ఈ పార్సెల్ వద్దు", "মুঝে কাল চাই পার্সেল", "مجھے کل پارسل چاہیے"])
def test_an_unreadable_script_goes_to_the_desk_at_once(customer, said):
    c = customer()
    assert "Our team will reply to you here." in c.say(said) and desk(c) == ("NEEDS_DESK", "unclear")
    with c.ctx.db.tx() as conn:
        before = conn.execute("SELECT count(*) AS n FROM message").fetchone()["n"]
    c.wait(60)
    with c.ctx.db.tx() as conn:
        assert conn.execute("SELECT count(*) AS n FROM message").fetchone()["n"] == before


def test_roman_letters_are_asked_again(customer):
    c = customer()
    c.say("Naaku ee parcel vaddu")
    assert c.row["phase"] != "NEEDS_DESK"


# ---- H22: a person, on the first message
@pytest.mark.parametrize(
    "said",
    ["I need help", "please call me back", "is anyone there?", "I want to raise a complaint", "shikayat karni hai", "help venum"],
)
def test_asking_for_help_reaches_a_person(customer, said):
    c = customer()
    c.say(said)
    assert desk(c) == ("NEEDS_DESK", "asked_human")


# ---- H40: the language
def test_an_address_or_an_unread_message_does_not_change_the_language(customer):
    c = customer()
    c.say("near SBI Bank")
    assert c.row["language"] == "en"
    c.say("Naaku ee parcel vaddu")
    assert c.row["language"] == "en"
    c.say("कल शाम को")
    assert c.row["language"] == "hi"


@pytest.mark.parametrize(
    "said, lang", [("mujhe parcel kal shaam ko chahiye", "hinglish"), ("naalaiku kaalaila anuppunga", "tanglish")]
)
def test_everyday_words_of_another_language_change_it_at_once(customer, said, lang):
    c = customer()
    c.say(said)
    assert c.row["language"] == lang
