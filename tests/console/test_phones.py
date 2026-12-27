"""Operators see the last 4 digits of a phone number, however the customer typed it."""

import pytest

from console.words import hide_phones


@pytest.mark.parametrize(
    "phone",
    [
        "9876543210", "98765 43210", "98765-43210", "987 654 3210", "9876 543 210", "98-76-54-32-10", "987.654.3210",
        "9 8 7 6 5 4 3 2 1 0", "9876 543210", "98765 - 43210", "98765–43210", "+919876543210", "+91 987 654 3210",
        "+91-9876-543-210", "91 98765 43210", "0091 98765 43210", "098765 43210", "0 987 654 3210", "०९८७६५४३२१०",
        "९८७ ६५४ ३२१०",
    ],
)  # fmt: skip
def test_a_phone_is_hidden(phone):
    last = "".join(c for c in phone if c.isdigit())[-4:]
    assert hide_phones(f"call me on {phone}, thanks") == f"call me on ••••{last}, thanks"
    assert hide_phones(f"({phone})") == f"(••••{last})" and hide_phones(phone) == f"••••{last}"


def test_other_ways_to_write_it():
    assert hide_phones("(+91) 987 654 3210") == "(+91) ••••3210"
    assert hide_phones("080-2345 6789") == "••••6789"  # a landline
    assert hide_phones("+1 415 555 2671") == "••••2671"
    assert hide_phones("9876543210 or 987 654 3210") == "••••3210 or ••••3210"


@pytest.mark.parametrize(
    "text",
    [
        "411001", "411 001", "pin 411001", "pincode 411001, flat 1203", "1203 411001", "26-12-2026 14:00",
        "2026-12-26 10:30", "2026-12-26 10 to 12", "Rs 1299", "12 MG Road, Pune 411001", "Rs 649, 1299, 899",
        "AWB DLV90123", "1200 1500 2000",
    ],
)  # fmt: skip
def test_pincodes_dates_and_prices_stay(text):
    assert hide_phones(text) == text


def test_a_long_text_takes_no_time():
    for bad in ("9 " * 20_000, "9" * 40_000, "98765" + " " * 40_000, "+" * 40_000, "9-" * 20_000 + "x"):
        hide_phones(bad)
