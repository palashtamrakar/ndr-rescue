"""A customer who sends only a new number corrects one number of the address we have. Never the wrong one."""

import pytest

from chat import house


@pytest.mark.parametrize(
    ("old", "said", "new"),
    [
        ("12 MG Road", "house number is 14", "14 MG Road"),
        ("Sector 21, House 5", "house number is 14", "Sector 21, House 14"),
        ("Flat 3, 12 MG Road", "house number is 14", None),  # the 3 or the 12? Ask
        ("Flat 3, 12 MG Road", "flat number is 14", "Flat 14, 12 MG Road"),
        ("Flat No. 3, House No. 12, MG Road", "door no 14", "Flat No. 3, House No. 14, MG Road"),
        ("Flat 3B, Lake View", "house number is 4", "Flat 4, Lake View"),
        ("H.No 12/3, 5th Cross", "makaan number 14/3 hai", "H.No 14/3, 5th Cross"),
        ("B-12 Green Park", "house number is 14", "B-14 Green Park"),
        ("B-12 Green Park", "C-14", "C-14 Green Park"),
        ("12, 100 Feet Road", "house number is 14", "14, 100 Feet Road"),
        ("मकान नंबर 12, सेक्टर 21", "मकान नंबर 14 है", "मकान नंबर 14, सेक्टर 21"),
        ("வீட்டு எண் 12, 3 காந்தி தெரு", "வீட்டு எண் 14", "வீட்டு எண் 14, 3 காந்தி தெரு"),
        # The only number is not a house number, or the house number is not there yet: ask
        ("Sector 21, Rose Villa", "house number is 14", None),
        ("100 Feet Road, Rose Villa 7th floor", "house number is 14", None),
        ("5th Cross, MG Road", "house number is 14", None),
        ("12 MG Road", "flat number is 14", None),  # a flat in number 12, or 14 in place of 12?
        ("Sector 21, House 5", "14", None),
    ],
)
def test_only_the_number_that_is_meant_changes(old, said, new):
    number = house.only_number(said.replace("house number is ", "").replace("flat number is ", ""))
    assert number and house.swap(old, number, house.unit(said)) == new


@pytest.mark.parametrize(
    ("line", "number"),
    [("14", "14"), ("flat no 14", "14"), ("Door no: 14/2", "14/2"), ("ghar ka number 14 hai", "14"), ("B-14", "B-14"),
     ("14 MG Road", None), ("Flat 3, 12 MG Road", None), ("Sector 21", None), ("14 Lane", None), ("", None), (None, None)],
)  # fmt: skip
def test_a_line_that_is_only_a_house_number(line, number):
    assert house.only_number(line) == number
