"""Chats that once recorded the wrong thing, or lost the customer (reviews/agentic flow review.md, P1 to P13)."""

import pytest

ADDRESS, REFUSED, NO_CASH = "ADDRESS_ISSUE", "CUSTOMER_REFUSED", "COD_NOT_READY"


def test_a_menu_number_is_never_the_house_number(customer):  # P1
    c = customer(reason=ADDRESS)
    assert "house number" in c.say("no", "3")
    heard = c.say("near Shiva temple, 600040")
    assert "house number" in heard and "pincode" not in heard and c.wrote() == []
    c = customer()
    c.say("3", "blue elephant xyz", "3 and my pincode is 600040")
    assert c.row["draft"]["address"] == {"pincode": "600040"}


def test_a_delivery_wish_is_not_part_of_the_address(customer):  # P2
    c = customer(reason=ADDRESS)
    heard = c.say("My address is 14 Lake View Road, near City Mall, 560034 and please come on Friday morning")
    assert "address: 14 Lake View Road, near City Mall, pincode 560034." in heard
    assert "Friday 25 December, morning" in c.say("yes")  # the wish is kept for the next question
    c.say("yes")
    (_, address), (_, slot) = c.wrote()
    assert "Friday" not in address and slot == "2026-12-25 morning"


def test_a_new_house_number_keeps_the_street(customer):  # P2
    c = customer(reason=ADDRESS)
    c.say("12 MG Road, near water tank, 411001")
    assert "14 MG Road, near water tank" in c.say("no, house number is 14")


@pytest.mark.parametrize(
    ("lang", "said"),
    [("en", "there is no landmark"), ("hi", "कोई लैंडमार्क नहीं है"), ("ta", "லேண்ட்மார்க் எதுவும் இல்லை"),
     ("hi", "koi landmark nahi hai"), ("ta", "edhuvum illa")],
)  # fmt: skip
def test_no_landmark_is_never_the_landmark(customer, lang, said):  # P2, P13
    c = customer(reason=ADDRESS, lang=lang)
    c.say("12 MG Road, 411001", said)
    assert c.heard and c.row["open_question"]["missing"] == ["landmark"]
    assert c.row["draft"]["address"] == {"line1": "12 MG Road", "pincode": "411001"}


def test_an_address_in_three_messages(customer):  # P13
    c = customer(reason=ADDRESS)
    assert "12 MG Road, near the old post office, pincode 411001" in c.say(
        "12 MG Road", "near the old post office", "411001"
    )
    c.say("yes")
    assert c.wrote()[0][0] == "ADDRESS_UPDATED"


@pytest.mark.parametrize("before", ["thursday", "tomorrow evening"])
@pytest.mark.parametrize("said", ["25th evening", "25 december evening", "25/12 evening", "25 ko shaam"])
def test_a_named_date_is_the_date_that_is_booked(customer, before, said):  # P3
    c = customer()
    c.say(before, said, "yes")
    assert c.wrote() == [("REATTEMPT_SCHEDULED", "2026-12-25 evening")]


def test_a_date_that_cannot_be_booked_never_becomes_the_day_we_asked_about(customer):  # P3
    c = customer()
    assert "We can only book up to Saturday 26 December." in c.say("thursday", "30th evening")
    c = customer()
    assert "Which day" in c.say("thursday", "20th evening")


def test_one_means_the_same_line_until_a_new_list_is_shown(customer):  # P4
    c = customer(reason=REFUSED)
    assert "Shall I return it?" in c.say("2")
    heard = c.say("1")
    assert "Shall I return it?" in heard and "1. " not in heard
    assert "1. Talk to a person" in c.say("1")  # the new list
    c.say("1")
    assert c.wrote() == [] and c.row["phase"] == "NEEDS_DESK"


@pytest.mark.parametrize("said", ["my mother ordered it", "No, I ordered it", "no keep it", "no return"])
def test_somebody_at_home_ordered_it(customer, said):  # P4
    c = customer(reason=REFUSED)
    assert "will not return" in c.say("2", said) and "1. " in c.heard


@pytest.mark.parametrize("no", ["vendam", "வேண்டாம்", "venaam pa"])
def test_tamil_no_to_a_booking_is_not_a_return(customer, no):  # P5
    c = customer(lang="ta")
    c.say("naalai maalai", no)
    assert c.row["phase"] == "COLLECTING" and c.row["open_question"]["kind"] == "choice"
    c.say("aama")
    assert c.wrote() == []


def test_tamil_no_to_the_parcel_is_still_a_return(customer):  # P5
    c = customer(lang="ta", reason=REFUSED)
    c.say("vendam", "aama")
    assert c.wrote()[0][0] == "RTO_CONFIRMED"


@pytest.mark.parametrize(
    "said",
    ["I will pay cash", "cash is ready", "cash ready hai", "I have the cash now", "no, I will pay cash"],
)
def test_cash_is_not_online_payment(customer, said):  # P7
    c = customer(reason=NO_CASH)
    assert "online" not in c.say(said) and "Which delivery time suits you?" in c.heard


def test_cash_and_a_day_and_changing_ones_mind(customer):  # P7, P15
    c = customer(reason=NO_CASH)
    assert "What time on Thursday 24 December?" in c.say("I have the cash now, send it tomorrow")


@pytest.mark.parametrize(
    "said", ["I will pay cash", "no wait, I will pay cash", "no I'll pay cash", "No, cash"]
)
def test_cash_after_all(customer, said):  # P7
    c = customer(reason=NO_CASH)
    assert "not changed anything" in c.say("1", said) and c.wrote() == []


@pytest.mark.parametrize(
    ("said", "slot"),
    [("1", "morning"), ("2", "afternoon"), ("3", "evening"), ("5", "evening"), ("1 pm", "afternoon"), ("11", "morning")],
)  # fmt: skip
def test_a_number_for_the_time_of_day(customer, said, slot):  # P8
    c = customer()
    c.say("friday", said, "yes")
    assert c.wrote() == [("REATTEMPT_SCHEDULED", f"2026-12-25 {slot}")]


def test_after_a_refused_change_the_customer_can_still_book(customer):  # P10
    c = customer(reason=NO_CASH)
    shipment = c.tms.tenant("test-tms-key").shipments.pop(c.awb)
    assert "did not accept" in c.say("pay online", "yes") and c.row["phase"] == "NEEDS_DESK"
    c.tms.tenant("test-tms-key").shipments[c.awb] = shipment
    assert "Friday 25 December, morning" in c.say("friday morning")
    c.say("yes")
    assert c.wrote() == [("REATTEMPT_SCHEDULED", "2026-12-25 morning")]


def test_who_asked_for_a_person_waits_for_one(customer):  # P10: changing this needs the client's yes
    c = customer()
    c.say("talk to a person", "tomorrow evening")
    assert "Our team has your message" in c.heard and c.say("tomorrow evening") == "" and c.wrote() == []


@pytest.mark.parametrize(
    "said", ["yes", "I want it", "haan chahiye", "my wife ordered it", "don't return it"]
)
def test_yes_i_still_want_it(customer, said):  # P15
    c = customer(reason=REFUSED)
    assert "Which delivery time suits you?" in c.say(said)
