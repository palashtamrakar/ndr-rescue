"""Every option the bot can offer can be chosen by its number, and the number is never read as anything else."""

import pytest

from nlu.reader import Reader

ACTS = ["request_slot", "fix_address", "pay_online", "refuse_delivery", "ask_human"]
READER = Reader()


def menu(n):
    return {"kind": "choice", "options": [{"act": ACTS[i % len(ACTS)]} for i in range(n)]}


@pytest.mark.parametrize("n", range(1, 10))
def test_every_number_of_every_menu_length_is_accepted(n):
    for k in range(1, n + 1):
        for text in (str(k), f"{k}.", f"{k})", f"option {k}", f"{k} please"):
            r = READER.read(text, menu(n))
            assert (r["status"], r["choice"], r["acts"]) == ("ok", k, [ACTS[(k - 1) % len(ACTS)]]), text


@pytest.mark.parametrize("text", ["0", "6", "9", "10", "55", "1 2", "²³"])
def test_a_number_that_is_not_offered_is_never_a_choice(text):
    assert READER.read(text, menu(5))["choice"] is None


@pytest.mark.parametrize("text", ["५", "௫"])
def test_hindi_and_tamil_digits(text):
    assert READER.read(text, menu(5))["choice"] == 5


def test_the_number_of_a_choice_is_not_a_house_number():
    r = READER.read("2", menu(5))
    assert r["acts"] == ["fix_address"] and r["address"]["line1"] is None
    assert r["missing"] == ["line1", "landmark", "pincode"]
