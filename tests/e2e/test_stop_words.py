"""The words around STOP, with the whole app: who we are, "I did not say stop", and a wish for silence in a script that
the bot does not speak."""

import pytest


@pytest.mark.parametrize("said", ["why am I getting this message", "who is messaging me"])
def test_the_bot_says_who_we_are_and_asks_again(customer, said):
    c = customer()
    c.say("tomorrow evening")
    asked = c.row["open_question"]
    answer = c.say(said)
    assert "Dellivery" in answer and "evening" in answer
    assert c.row["open_question"]["kind"] == asked["kind"] == "confirm" and c.row["phase"] == "AWAITING_CONFIRMATION"


def test_i_did_not_say_stop_opts_nobody_out(customer):
    c = customer()
    assert c.say("I did not say stop")
    assert not c.row["suppressed"] and not c.row["stop_check"] and c.row["phase"] != "NEEDS_DESK"


@pytest.mark.parametrize("said", ["podhum", "enna vidunga", "నాకు మెసేజ్ చేయవద్దు", "আমাকে মেসেজ করবেন না"])
def test_after_a_wish_for_silence_a_person_decides(customer, said):
    c = customer()
    assert not c.say(said)  # nothing is sent after a possible STOP
    assert c.row["stop_check"] and not c.row["suppressed"] and c.row["desk_reason"] == "stop_check"
    assert not c.say("I did not say stop")  # also silent: the desk reads it and decides
    assert c.row["stop_check"] and c.row["phase"] == "NEEDS_DESK" and c.wrote() == []
