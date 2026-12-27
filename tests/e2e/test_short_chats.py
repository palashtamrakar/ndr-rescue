"""36 short chats that a real person could write, each with what a good bot does. The other tests ask whether the
right thing was recorded. These ask whether the customer got a useful answer.

Every scored answer must (1) say something, (2) not say "did not understand", or "I can only help" to a plain
message, and (3) do the thing named in the last column. All messages are invented."""

import re

import pytest

LOST = ("did not understand", "I can only help with this delivery")


def has(*words):
    return lambda c, t: any(w.lower() in t.lower() for w in words)


def reads_back(*words):
    return lambda c, t: "Please check" in t and all(w in t for w in words)


def both(*checks):
    return lambda c, t: all(check(c, t) for check in checks)


def offers_slots(c, t):
    return "delivery time" in t and "1. " in t


def says_when(c, t):
    return bool(re.search(r"\b(minutes|hours?|by \d|before \d|today|tomorrow)\b", t))


def anything(c, t):
    return bool(t)


MENU = has("1. ")
FRIDAY = has("Friday 25 December")
LONG_MENU = ("3", "blue elephant xyz")  # an unread answer to "which day?" brings the menu with five choices
REFUSED, NO_CASH, ADDRESS = "CUSTOMER_REFUSED", "COD_NOT_READY", "ADDRESS_ISSUE"

# name, how the chat starts, messages before the scored ones, [(message, what a good answer does)]. A number is a tap.
CHATS = [
    ("greeting", {}, (), [("hello", MENU)]),
    ("greeting, long", {"reason": NO_CASH}, (), [("Hi, good morning", MENU)]),
    ("greeting, Hindi", {}, (), [("namaste bhaiya", MENU)]),
    ("fifth choice, digit", {}, LONG_MENU, [("5", has("return it"))]),
    ("fifth choice, word", {}, LONG_MENU, [("five", has("return it"))]),
    ("fifth choice, its own words", {}, LONG_MENU, [("Return the parcel", has("return it"))]),
    ("fifth choice, a tap", {}, LONG_MENU, [(5, has("return it"))]),
    ("first choice, word", {"reason": NO_CASH}, (), [("one", has("online payment"))]),
    ("a number that is not there", {"reason": NO_CASH}, (), [("7", both(has("1 to 3"), MENU))]),
    ("a date", {}, (), [("can we do this on 25th morning?", reads_back("Friday 25 December, morning"))]),
    ("a date for a day question", {}, ("3",), [("25 dec", FRIDAY)]),
    ("day and time", {}, (), [("I would like delivery on Friday evening", reads_back("Friday 25", "evening"))]),
    ("any time tomorrow", {}, (), [("any time tomorrow is ok", has("Thursday 24"))]),
    ("any time", {}, ("friday",), [("anytime", FRIDAY)]),
    ("try again", {}, (), [("please try again", MENU)]),
    ("wants it", {}, (), [("I want my parcel", MENU)]),
    ("wants it, Hinglish", {"lang": "hi"}, (), [("mujhe parcel chahiye", both(MENU, lambda c, t: "समझ नहीं" not in t))]),
    ("the earliest", {}, (), [("the earliest one you have", reads_back("Thursday 24 December, morning"))]),
    ("no return", {"reason": REFUSED}, (), [("no return, deliver it", offers_slots)]),
    ("still wants it", {"reason": REFUSED}, (), [("yes I still want the parcel", offers_slots)]),
    ("keeps it", {"reason": REFUSED}, ("2",), [("no keep it", has("will not return"))]),
    ("no cash", {"reason": NO_CASH}, (), [("I don't have cash", has("online"))]),
    ("how much", {"reason": NO_CASH}, (), [("how much do I have to pay?", has("649"))]),
    ("address is right", {"reason": ADDRESS}, (), [("my address is correct, I was not home", offers_slots)]),
    ("moved house", {}, (), [("I have moved to a new house", has("house number"))]),
    ("who sent it", {}, (), [("who sent it?", has("boAt"))]),
    ("why not delivered", {}, (), [("why was it not delivered?", has("could not reach"))]),
    ("is it real", {}, (), [("is this a real message or a scam?", has("Dellivery"))]),
    ("will they call", {}, (), [("will the delivery boy call me before coming?", MENU)]),
    ("yes, and a wish", {}, ("friday morning",), [("yes but call before coming", has("Booked"))]),
    ("yes, thanks", {}, ("friday morning",), [("yes. thank you so much", has("Booked"))]),
    ("asks for a person", {}, (), [("I want to talk to someone", says_when)]),
    ("after a refused change", {"reason": NO_CASH, "known": False}, ("pay online", "Yes, correct"),
     [("hello?", anything), ("can we do Friday 25 December morning instead?", FRIDAY), ("please reply", anything)]),
    ("change after booking", {}, ("friday evening", "yes"),
     [("can you make it morning instead", has("change")), ("hello, any update?", anything)]),
    ("when will it come", {}, ("friday evening", "yes"), [("when will it come?", FRIDAY)]),
    ("off topic", {}, (), [("who won the match?", MENU)]),
]  # fmt: skip

# Not fixed yet. Each has its problem number in reviews/agentic flow review.md. A fix must also remove the line here.
OPEN = {
    "try again": "P9: read as a possible STOP. A change to STOP needs the client's yes",
    "after a refused change": "P9: 'please reply' is read as a possible STOP",
    "is it real": "P9 and P19",
    "address is right": "no answer for it yet, see C2 in the notes",
    "moved house": "the two readers disagree",
    "who sent it": "P19: questions have no answers of their own yet",
    "why not delivered": "P19",
    "will they call": "P19",
    "yes, and a wish": "P20: only a plain yes books",
    "yes, thanks": "P20",
    "asks for a person": "P21: no promised time from the client yet",
    "change after booking": "the two readers disagree",
}


def _case(c):
    marks = [pytest.mark.xfail(reason=OPEN[c[0]], strict=True)] if c[0] in OPEN else []
    return pytest.param(*c, id=c[0], marks=marks)


@pytest.mark.parametrize("name, start, before, scored", [_case(c) for c in CHATS])
def test_a_useful_answer(customer, name, start, before, scored):
    c = customer(**start)
    c.say(*before)
    for message, good in scored:
        answer = c.tap(message) if isinstance(message, int) else c.say(message)
        lost = LOST[:1] if name == "off topic" else LOST
        assert answer, f"no answer to {message!r}"
        assert not any(x in answer for x in lost) and good(c, answer), answer
