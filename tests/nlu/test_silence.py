"""What the user decided on 27 December 2026 about STOP. The sentences are our own."""

import pytest

from nlu.reader import Reader

ASKED = (
    None,
    {"kind": "confirm", "pending": {"act": "request_slot", "day": "FRI", "slot": "morning"}},
    {"kind": "confirm", "pending": {"act": "refuse_delivery"}},
    {"kind": "address", "missing": ["line1", "landmark", "pincode"]},
    {"kind": "slot", "day": "FRI"},
)


@pytest.fixture(scope="module")
def read():
    reader = Reader()
    return lambda text, asked=None: reader.read(text, asked)


@pytest.mark.parametrize("text", [
    "I did not say stop", "I didn’t say stop!", "no, I never said stop", "maine stop nahi bola", "मैंने स्टॉप नहीं कहा",
    "naan stop sollala", "நான் ஸ்டாப் சொல்லல",
])  # fmt: skip
def test_i_did_not_say_stop_is_no_stop(read, text):
    for asked in ASKED:
        out = read(text, asked)
        assert (out["status"], out["acts"], out["why"], out["stop_hint"]) == ("ok", ["off_topic"], "not_a_stop", False)


def test_a_wish_beside_it_is_heard(read):
    assert read("I did not say stop, send it tomorrow evening")["acts"] == ["request_slot"]


@pytest.mark.parametrize("text", [
    "didn't I say stop?", "did I not say stop", "I didn't say stop for fun", "I did not say stop. Now I do: stop",
    "maine stop nahi bola tha kya? message band karo", "I said stop", "who is messaging me? stop it",
])  # fmt: skip
def test_the_opposite_is_still_a_stop(read, text):
    for asked in ASKED:
        assert read(text, asked)["status"] in ("stop", "pause")


@pytest.mark.parametrize("text", [
    "stop at the main gate please", "why did you message so late", "the driver did not stop", "call mat karo, message karo",
    "I didn't ask you to stop", "please try again",
])  # fmt: skip
def test_the_examples_of_the_review_stop_nobody(read, text):
    assert read(text)["status"] not in ("stop", "pause")


@pytest.mark.parametrize("text", ["who is messaging me", "Who's texting me?", "mujhe kaun message kar raha hai"])
def test_who_is_messaging_me_is_a_question(read, text):
    assert read(text)["why"] == "who_are_you"


@pytest.mark.parametrize("text", [
    "podhum", "Podhum podhum!", "போதும்", "enna vidunga", "ennai vidungal", "என்னை விடுங்க", "ab aur nahi", "अब और नहीं", "no more now",
    "আমাকে মেসেজ করবেন না", "আমাকে মেসেজ পাঠিও না", "স্টপ",
    "నాకు మెసేజ్ చేయవద్దు", "నాకు మెసేజ్‌లు పంపకండి",
    "ನನಗೆ ಮೆಸೇಜ್ ಮಾಡಬೇಡಿ", "ನನಗೆ ಸಂದೇಶ ಕಳುಹಿಸಬೇಡಿ",
    "എനിക്ക് മെസേജ് അയക്കരുത്", "എനിക്ക് സന്ദേശം അയയ്ക്കരുത്",
    "મને મેસેજ ન કરો", "મને મેસેજ મોકલશો નહીં",
    "مجھے میسج نہ کریں", "مجھے پیغام مت بھیجیں", "مجھے ميسج مت كرو",
])  # fmt: skip
def test_leave_me_alone_pauses_and_a_person_decides(read, text):
    for asked in ASKED:
        out = read(text, asked)
        assert (out["status"], out["acts"], out["stop_hint"]) == ("pause", [], True), asked


@pytest.mark.parametrize("text", [
    "veedu number 12 podhum", "no more delays please, tomorrow evening", "ek aur baar bhej do",
    "আমাকে মেসেজ করুন", "મને મેસેજ કરો", "مجھے میسج کریں", "ನಾಳೆ ಬನ್ನಿ", "నాకు రేపు కావాలి",
])  # fmt: skip
def test_near_misses_do_not_pause(read, text):
    assert read(text)["status"] not in ("stop", "pause")
