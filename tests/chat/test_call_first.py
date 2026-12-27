""" "Call me before coming": the bot books first, then the desk gets the wish. "Please call me" stays a wish for a person."""

import time

import pytest

from chat.words import wants_call_first, without_call_first


@pytest.mark.parametrize(
    "text, rest",
    [
        ("call me before coming", ""),
        ("ask the driver to call me on arrival", ""),
        ("tomorrow evening, and call me before you come", "tomorrow evening"),
        ("yes but call before coming", "yes"),
        ("call karke aana", ""),
        ("kal shaam ko bhejo aur aane se pehle call karna", "kal shaam ko bhejo"),
        ("कल शाम को आइए, आने से पहले कॉल करना", "कल शाम को आइए"),
        ("phone panni vaanga", ""),
        ("naalai maalai, call pannittu vaanga", "naalai maalai"),
        ("வர்றதுக்கு முன்னாடி கால் பண்ணுங்க", ""),
    ],
)
def test_the_wish_and_the_rest(text, rest):
    assert wants_call_first(text) and without_call_first(text) == rest


@pytest.mark.parametrize(
    "text",
    [
        "please call me", "call me before 5 pm", "call me tomorrow", "mujhe call karo", "enakku call pannunga",
        "do not call me before coming", "why did nobody call before coming", "bina call karke aana",
        "will the delivery boy call me before coming?", "stop, and never call before coming", "aane se pehle call mat karna",
    ],
)  # fmt: skip
def test_no_such_wish(text):
    assert not wants_call_first(text) and without_call_first(text) == text


def test_long_text_is_quick():
    began = time.perf_counter()
    for text in ("please " * 70, "call me " * 60, "aur ek baar " * 40, "ask the boy to " * 33, "எனக்கு ஒரு தடவை " * 30):
        wants_call_first(text)
    assert time.perf_counter() - began < 0.5
