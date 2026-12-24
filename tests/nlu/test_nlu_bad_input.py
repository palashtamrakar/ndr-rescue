"""read() never raises, and bad input never hides a STOP (final approach.md, sections 4 and 7)."""

import logging
import random

import nlu_scoring as score
import pytest
from test_nlu_contract import check_shape

from nlu import validate
from nlu.reader import Reader
from nlu.rules import checks


@pytest.fixture(scope="module")
def reader():
    return Reader()


def option(**kw):
    return {"act": "request_slot", "day": "TOMORROW", "slot": "evening", **kw}


BADLY_FORMED = {
    "not a mapping: text": "slot",
    "not a mapping: list": ["x"],
    "not a mapping: empty list": [],
    "not a mapping: number": 5,
    "not a mapping: zero": 0,
    "unknown kind": {"kind": "weird"},
    "kind is a list": {"kind": []},
    "choice without options": {"kind": "choice"},
    "choice with none": {"kind": "choice", "options": None},
    "choice with an empty list": {"kind": "choice", "options": []},
    "choice with ten": {"kind": "choice", "options": [option()] * 10},
    "choice with options as text": {"kind": "choice", "options": "12"},
    "choice option without act": {"kind": "choice", "options": [{}]},
    "choice option not a mapping": {"kind": "choice", "options": ["request_slot"]},
    "choice unknown act": {"kind": "choice", "options": [option(act="fly")]},
    "choice unknown day": {"kind": "choice", "options": [option(day="NOPE")]},
    "choice unknown slot": {"kind": "choice", "options": [option(slot="night")]},
    "slot unknown day": {"kind": "slot", "day": "NOPE"},
    "slot day is a number": {"kind": "slot", "day": 5},
    "day unknown slot": {"kind": "day", "slot": "night"},
    "day slot is a list": {"kind": "day", "slot": ["morning"]},
    "confirm without pending": {"kind": "confirm"},
    "confirm pending none": {"kind": "confirm", "pending": None},
    "confirm pending empty": {"kind": "confirm", "pending": {}},
    "confirm pending as text": {"kind": "confirm", "pending": "request_slot"},
    "confirm unknown act": {"kind": "confirm", "pending": option(act="fly")},
    "confirm unknown day": {"kind": "confirm", "pending": option(day="NOPE")},
    "confirm unknown slot": {"kind": "confirm", "pending": option(slot="night")},
    "confirm delivery without day": {
        "kind": "confirm",
        "pending": {"act": "request_slot", "slot": "morning"},
    },
    "confirm delivery without slot": {"kind": "confirm", "pending": {"act": "request_slot", "day": "FRI"}},
    "address missing as text": {"kind": "address", "missing": "pincode"},
    "address missing a number": {"kind": "address", "missing": 3},
    "address unknown part": {"kind": "address", "missing": ["city"]},
    "address part is a number": {"kind": "address", "missing": [1]},
}
WELL_FORMED = [
    None,
    {},
    {"kind": None},
    *score.QUESTIONS.values(),
    {"kind": "choice", "options": [option()] * 9},
    {"kind": "choice", "options": ({"act": "pay_online"},)},
    {"kind": "slot"},
    {"kind": "day", "slot": None},
    {"kind": "confirm", "pending": {"act": "fix_address"}},
    {"kind": "confirm", "pending": {"act": "pay_online", "day": None, "slot": None}},
    {"kind": "address"},
    {"kind": "address", "missing": []},
    {"kind": "address", "missing": None},
]
TEXTS = ["1", "evening", "haan", "stop messaging me", "a" * 6000, "", None]


@pytest.mark.parametrize("name", BADLY_FORMED)
def test_badly_formed_question(reader, name):
    asked = BADLY_FORMED[name]
    for text in TEXTS:
        out = reader.read(text, asked)
        check_shape(out)
        if text and len(text) > 500:
            assert (out["status"], out["why"]) == ("pause", "too_long")
        elif text == "stop messaging me":
            assert out["status"] in ("stop", "pause"), "a bad question must not hide a STOP"
        else:
            assert (out["status"], out["why"], out["acts"]) == ("unsure", "bad_question", []), text


@pytest.mark.parametrize("asked", WELL_FORMED)
def test_well_formed_question(reader, asked):
    assert not validate.bad_question(asked)
    assert reader.read("haan", asked)["why"] != "bad_question"


@pytest.mark.parametrize("pending", ["missing", None, {}])
def test_yes_with_nothing_waiting_is_never_a_yes(reader, pending):
    asked = {"kind": "confirm"} if pending == "missing" else {"kind": "confirm", "pending": pending}
    for text in ("haan", "yes", "ok"):
        out = reader.read(text, asked)
        assert (out["status"], out["acts"]) == ("unsure", [])
    assert reader.read("stop", asked)["status"] in ("stop", "pause")
    assert reader.read("haan", score.CONFIRM)["acts"] == ["confirm"]


@pytest.mark.parametrize("length, status", [(500, "unsure"), (501, "pause"), (100_000, "pause")])
def test_long_messages_go_to_a_person(reader, length, status):
    out = reader.read(("x " * length)[:length])
    assert out["status"] == status
    if status == "pause":
        assert out["why"] == "too_long" and out["acts"] == [] and out["stop_hint"]


def test_a_stop_at_the_end_of_a_long_message_is_not_lost(reader):
    assert reader.read("please deliver tomorrow " * 40 + "STOP messaging me")["status"] == "pause"


@pytest.mark.parametrize("text", [5, 3.2, b"yes", ["yes"], {"text": "yes"}, object()])
def test_text_that_is_not_text(reader, text):
    out = reader.read(text)
    check_shape(out)
    assert (out["status"], out["why"]) == ("unsure", "bad_text")


@pytest.mark.parametrize("chat", ["fr", "", None, 5, ["en"]])
def test_unknown_chat_language(reader, chat):
    assert reader.read("560038", None, chat)["language"] == "en"


def test_an_error_inside_is_reported_not_raised(reader, monkeypatch, caplog):
    def broken(text):
        raise KeyError(text)

    monkeypatch.setattr(checks, "predict", broken)
    with caplog.at_level(logging.ERROR, logger="nlu"):
        out = reader.read("secret 560038", score.CONFIRM, "hinglish")  # too short to switch language
    check_shape(out)
    assert (out["status"], out["why"], out["language"]) == ("unsure", "reader_error", "hinglish")
    assert "KeyError" in caplog.text and "secret" not in caplog.text


def test_random_junk(reader):
    pick = random.Random(7)
    pool = "abc xyz 0123456789 .,!?;:-'\"\n\t\x00\ud800‍️ ।नहींहाँவேண்டாம்🙂🛑👍१२३४"
    words = ["stop", "nahi", "kal", "yes", "cancel", "tomorrow", "5", "not", "but", "वापस", "வேண்டாம்", "😡"]
    values = [None, 1, "", "x", [], {}, ["pincode"], "TOMORROW", "evening", "request_slot", True]
    keys = ["kind", "options", "pending", "day", "slot", "missing", "act"]
    kinds = ["choice", "slot", "day", "confirm", "address"]
    for n in range(3000):
        if n % 2:
            text = "".join(pick.choice(pool) for _ in range(pick.randrange(60)))
        else:
            text = " ".join(pick.choice(words) for _ in range(pick.randrange(1, 12)))
        if n % 3 == 0:
            asked = {k: pick.choice(values) for k in pick.sample(keys, 3)} | {"kind": pick.choice(kinds)}
        else:
            asked = pick.choice(list(score.QUESTIONS.values()))
        out = reader.read(text, asked)
        check_shape(out)
        assert out["why"] != "reader_error", (text, asked)
