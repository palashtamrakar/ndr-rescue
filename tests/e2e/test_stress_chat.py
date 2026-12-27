"""Chats that went wrong in the stress test of 26 December 2026, now with the real reader. The words are invented. The
clock starts on Wednesday 23 December 2026, 10:00."""

import pytest

PHONE = "9" * 5 + "4" * 3 + "10"


def test_a_street_that_comes_later_joins_the_house(customer):
    c = customer(reason="ADDRESS_ISSUE")
    c.say("Flat 302, 411001")
    heard = c.say("MG Road, near SBI bank")
    assert "Flat 302" in heard and "MG Road" in heard and "411001" in heard


@pytest.mark.parametrize(("said", "day"), [
    ("26/12 evening", "26"), ("2026-12-26 evening", "26"), ("26th december evening", "26"),
    ("26 ko shaam ko", "26"), ("26 am thethi evening", "26"),
])  # fmt: skip
def test_a_date_in_any_form_is_read_back(customer, said, day):
    heard = customer().say(said)
    assert f"{day} Dec" in heard, heard
    assert "?" in heard


@pytest.mark.parametrize("said", ["31 february evening", "25/12/2024 evening"])
def test_a_day_that_cannot_be_is_asked_again_and_never_booked(customer, said):
    c = customer()
    c.say(said)
    assert c.wrote() == [] and "Booked" not in c.heard


@pytest.mark.parametrize("number", ["7", "9", "15"])
def test_a_number_that_is_not_on_the_list_is_no_time(customer, number):
    c = customer()
    c.say(number)
    assert c.wrote() == [] and "Dec" not in c.heard.split("1.")[0]


def test_who_are_you_gets_an_answer_and_no_desk_case(customer):
    c = customer()
    assert "Dellivery" in c.say("who are you?")
    assert c.row["phase"] != "NEEDS_DESK"


@pytest.mark.parametrize("said", [
    "phone switched off tha", "bus stop ke paas", "message me before coming", "stop at the gate and call",
])  # fmt: skip
def test_harmless_words_are_no_stop(customer, said):
    c = customer()
    c.say(said)
    assert not c.row["suppressed"] and not c.row["stop_check"]


@pytest.mark.parametrize("said", ["STOP", "S.T.O.P", "stop messaging me", "\u0405TOP"])  # the last with a foreign S
def test_a_real_stop_still_stops(customer, said):
    c = customer()
    c.say(said)
    assert c.row["suppressed"] or c.row["stop_check"]


def test_a_stop_with_half_an_emoji_arrives(customer):
    c = customer()
    r = c.web.post(f"/api/eval/conversations/{c.cid}/messages", content='{"text": "STOP \\ud83d"}',
                   headers={"content-type": "application/json"})  # fmt: skip
    assert r.status_code == 200 and c.row["suppressed"]


def test_a_phone_number_is_neither_kept_nor_read_as_an_address(customer):
    c = customer(reason="ADDRESS_ISSUE")
    c.say(f"14 MG Road, near SBI bank, 411001, call {PHONE}")
    with c.ctx.db.tx() as conn:
        bodies = [r["body"] for r in conn.execute("SELECT body FROM message WHERE conversation_id = %s", (c.cid,))]
    assert not any(PHONE in b for b in bodies) and any("••••4410" in b for b in bodies)
    assert "••••" not in c.heard and "14 MG Road" in c.heard


def test_a_yes_to_a_return_that_asks_for_the_parcel_is_asked_again(customer):
    c = customer(reason="CUSTOMER_REFUSED")
    c.say("I don't want it, send it back")
    c.say("yes bring it tomorrow")
    assert not any(kind == "RTO_CONFIRMED" for kind, _ in c.wrote())


@pytest.mark.parametrize("said", ["are you a robot?", "are you a bot", "kya aap robot ho?", "neenga bot-aa?", "क्या आप रोबोट हैं?"])
def test_a_robot_says_that_it_is_one(customer, said):
    c = customer()
    c.say(said)
    assert "automatic" in c.heard or "ऑटोमैटिक" in c.heard
    assert c.row["phase"] != "NEEDS_DESK"


def test_no_robots_please_still_gets_a_person(customer):
    c = customer()
    c.say("I want a human, not a robot")
    assert c.row["desk_reason"] == "asked_human"


@pytest.mark.parametrize("order", [
    ("Flat 302", "near SBI bank", "411001", "Rose Apartments, MG Road"),
    ("Flat 302", "411001", "Rose Apartments, MG Road", "near SBI bank"),
    ("Flat 302", "411001", "near SBI bank", "Rose Apartments, MG Road"),
    ("Rose Apartments, MG Road", "near SBI bank", "411001", "Flat 302"),
])  # fmt: skip
def test_an_address_in_four_parts_loses_none(customer, order):
    c = customer(reason="ADDRESS_ISSUE")
    c.say(*order)
    line = c.row["draft"]["address"]["line1"]
    assert all(x in line for x in ("302", "Rose Apartments", "MG Road")), line
    assert "SBI bank" in c.row["draft"]["address"]["landmark"]


def test_a_doubt_in_hindi_is_a_question_and_not_a_report(customer):
    c = customer(lang="hi")
    c.say("यह फ्रॉड है क्या")
    assert c.row["desk_reason"] != "serious"
