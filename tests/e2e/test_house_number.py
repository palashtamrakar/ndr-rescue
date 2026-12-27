"""A corrected house number, with the real reader (reviews/code review.md, problem 8)."""

import pytest


@pytest.mark.parametrize(
    ("first", "then", "line"),
    [
        ("12 MG Road", "house number is 14", "14 MG Road"),
        ("Sector 21, House 5", "house number is 14", "Sector 21, House 14"),
        ("Flat 3, 12 MG Road", "flat number is 14", "Flat 14, 12 MG Road"),
        ("Flat 3, 12 MG Road", "flat no 14", "Flat 14, 12 MG Road"),  # the reader keeps this label
        ("मकान नंबर 12, सेक्टर 21", "मकान नंबर 14 है", "मकान नंबर 14, सेक्टर 21"),
    ],
)
def test_the_number_that_was_meant_is_read_back(customer, first, then, line):
    c = customer(reason="ADDRESS_ISSUE")
    c.say(f"{first}, near SBI bank, 411001")
    heard = c.say(then)
    assert f": {line}, " in heard and "SBI bank" in heard and "411001" in heard


def test_an_unclear_number_asks_for_the_whole_line(customer):
    c = customer(reason="ADDRESS_ISSUE")
    c.say("Flat 3, 12 MG Road, near SBI bank, 411001")
    assert "house number and street" in c.say("house number is 14")
    assert "Flat 3, 14 MG Road, near SBI bank, pincode 411001" in c.say("Flat 3, 14 MG Road")
    c.say("yes")
    assert c.wrote()[0] == ("ADDRESS_UPDATED", "Flat 3, 14 MG Road, 411001")


def test_a_number_alone_never_replaces_the_street(customer):
    c = customer(reason="ADDRESS_ISSUE")
    c.say("Flat 3, 12 MG Road, near SBI bank, 411001", "house number is 14")
    assert "Flat 14, 12 MG Road" in c.say("flat 14")  # now it is clear
    c = customer(reason="ADDRESS_ISSUE")
    c.say("Flat 3, 12 MG Road, near SBI bank, 411001", "house number is 14", "house number is 14")
    assert (c.row["phase"], c.row["desk_reason"]) == ("NEEDS_DESK", "unclear") and c.wrote() == []
