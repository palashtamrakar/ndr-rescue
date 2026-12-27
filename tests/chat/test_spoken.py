"""Dates and number words. Today is Wednesday 23 December 2026 unless a test says otherwise."""

from datetime import date

import pytest

from chat.spoken import option_number, with_weekdays

WED = date(2026, 12, 23)


@pytest.mark.parametrize(
    ("said", "read"),
    [
        ("25th evening", "friday evening"), ("25 December", "friday"), ("Dec 25", "friday"), ("25/12", "friday"),
        ("25-12-2026", "friday"), ("25/12/26 morning", "friday morning"), ("25", "friday"), ("25 evening", "friday evening"),
        ("on the 26th please", "saturday please"), ("kal nahi, 25 tareekh ko", "kal nahi, friday ko"),
        ("२५ दिसंबर शाम", "शुक्रवार शाम"), ("25 तारीख सुबह", "शुक्रवार सुबह"), ("25ஆம் தேதி காலை", "வெள்ளிக்கிழமை காலை"),
        ("டிசம்பர் 25 மாலை", "வெள்ளிக்கிழமை மாலை"), ("30th", "next month"), ("2 january", "next month"),
    ],
)  # fmt: skip
def test_a_date_becomes_its_weekday(said, read):
    assert with_weekdays(said, WED) == read


@pytest.mark.parametrize(
    "said",
    ["5 pm", "17:30", "10 to 12", "10-12", "between 10 and 12", "3", "20", "flat 25", "25 MG Road", "25/12 Lake Road",
     "rs 25", "₹25", "pincode 560025", "25th cross", "I ordered on 10 december", "yesterday", "you came on 22nd",
     "may 5 pm", "call 0000000025", "32/12", "25/13", ""],
)  # fmt: skip
def test_what_is_not_a_date_of_the_next_days_stays(said):
    assert with_weekdays(said, WED) == said


def test_an_order_date_is_not_a_wish():
    assert with_weekdays("I ordered on the 13th", date(2026, 12, 28)) == "I ordered on the 13th"
    assert with_weekdays("near 25th avenue", WED) == "near 25th avenue"


def test_a_second_line_is_not_the_second_of_january():
    new_years_eve = date(2026, 12, 31)
    assert with_weekdays("2nd", new_years_eve, options=3) == "2nd"
    assert with_weekdays("2 january", new_years_eve, options=3) == "saturday"
    assert with_weekdays("1 jan", date(2026, 12, 30)) == "friday"


@pytest.mark.parametrize(
    ("said", "number"),
    [("five", 5), ("Option two", 2), ("number three please", 3), ("paanch", 5), ("rendu", 2), ("do", 2), ("पाँच", 5),
     ("மூன்று", 3), ("nine", 9), ("no one", None), ("ok do", None), ("one more day", None), ("the second one", None),
     ("two or three", None), ("", None)],
)  # fmt: skip
def test_number_words(said, number):
    assert option_number(said) == number
