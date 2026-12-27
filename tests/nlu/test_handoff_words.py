"""More words for yes, for "a person" and for addresses, and scripts we cannot read (reviews/handoff_review.md)."""

import nlu_scoring as score
import pytest

from nlu import details
from nlu.reader import Reader

EVENING = {"kind": "confirm", "pending": {"act": "request_slot", "day": "TOMORROW", "slot": "evening"}}
MENU = {
    "kind": "choice",
    "options": [
        {"act": "request_slot", "day": "TOMORROW", "slot": "morning"},
        {"act": "request_slot", "day": "TOMORROW", "slot": "afternoon"},
        {"act": "request_slot"},
    ],
}


@pytest.fixture(scope="module")
def reader():
    return Reader()


# ---- H20: ordinary ways to say yes
SAYS_YES = [
    "go ahead", "Go ahead please", "yes go ahead", "book it", "please book it", "ok book it", "please do", "do it",
    "yes. thank you so much", "yes, thanks", "ok thank you, book it", "kar do", "haan kar do", "book kar do",
    "kar dijiye", "कर दो", "हाँ कर दीजिए", "बुक कर दो", "pannunga", "book pannunga", "seri pannidunga",
    "பண்ணுங்க", "சரி பண்ணிடுங்க", "புக் பண்ணுங்க",
]  # fmt: skip
NOT_YES = [
    "do not go ahead", "don't go ahead", "go ahead?", "should I go ahead", "don't book it", "do not book it",
    "book it?", "did you book it", "please do not", "please don't", "do it later", "do it tomorrow", "mat karo",
    "kar do?", "abhi mat kar do", "book mat karo", "kya kar do", "मत करो", "कर दो?", "बुक मत करो", "pannadhinga",
    "book panna vendam", "pannunga?", "பண்ணாதீங்க", "பண்ணுங்க?", "no thank you so much", "no. go ahead and cancel",
    "go ahead and cancel it", "book it for friday", "go ahead but in the morning",
]  # fmt: skip


@pytest.mark.parametrize("text", SAYS_YES)
def test_an_ordinary_yes_books(reader, text):
    assert reader.read(text, EVENING)["acts"] == ["confirm"]


@pytest.mark.parametrize("text", NOT_YES)
@pytest.mark.parametrize("asked", [EVENING, score.RETURN], ids=["book", "return"])
def test_with_not_or_a_question_it_is_no_yes(reader, text, asked):
    assert "confirm" not in reader.read(text, asked)["acts"]


def test_book_it_is_no_yes_to_a_return(reader):
    assert "confirm" not in reader.read("book it", score.RETURN)["acts"]


# ---- H22: asking for a person
A_PERSON = [
    "I need help", "need some help here", "can someone help me", "help me please", "please call me back",
    "is anyone there?", "is anybody there", "I want to raise a complaint", "I have a complaint",
    "shikayat karni hai", "mujhe shikayat karni hai", "help venum", "enakku help venum", "udhavi venum",
    "उत्तर नहीं मिला, शिकायत करनी है", "शिकायत दर्ज करनी है", "உதவி வேணும்", "எனக்கு உதவி வேண்டும்", "புகார் கொடுக்கணும்",
]  # fmt: skip


@pytest.mark.parametrize("asked", [None, MENU], ids=["nothing open", "a menu"])
@pytest.mark.parametrize("text", A_PERSON)
def test_asking_for_help_is_asking_for_a_person(reader, text, asked):
    assert reader.read(text, asked)["acts"] == ["ask_human"]


@pytest.mark.parametrize(
    "text",
    ["any time is fine", "anyone is fine", "either is ok", "I don't need help", "no complaints", "no help needed", "both ok"],
)
def test_these_do_not_ask_for_a_person(reader, text):
    assert "ask_human" not in reader.read(text, MENU)["acts"]


def test_any_time_still_means_either_slot(reader):
    assert reader.read("any time is fine", MENU)["acts"] == ["request_slot"]
    assert reader.read("anyone is fine", MENU)["why"] == "either_is_fine"


# ---- H23: a script the reader has never seen. Each sentence says "I do not want this parcel" or "send it tomorrow".
UNREADABLE = [
    "నాకు ఈ పార్సెల్ వద్దు", "আমি কাল পার্সেল চাই", "ನನಗೆ ನಾಳೆ ಪಾರ್ಸೆಲ್ ಬೇಕು", "എനിക്ക് നാളെ പാർസൽ വേണം",
    "મને કાલે પાર્સલ જોઈએ", "ਮੈਨੂੰ ਕੱਲ੍ਹ ਪਾਰਸਲ ਚਾਹੀਦਾ ਹੈ", "مجھے کل پارسل چاہیے", "मला? ok నాకు ఈ పార్సెల్ వద్దు",
]  # fmt: skip


@pytest.mark.parametrize("text", UNREADABLE)
@pytest.mark.parametrize("asked", [None, MENU, EVENING, score.RETURN], ids=["nothing", "menu", "book", "return"])
def test_a_script_we_cannot_read_is_named(reader, text, asked):
    out = reader.read(text, asked)
    assert (out["status"], out["why"]) == ("unsure", "unreadable")


@pytest.mark.parametrize(
    "text", ["Naaku ee parcel vaddu", "xyzzy blah", "👍", "???", "7", "कल शाम", "நாளை மாலை", "𝐨𝐤", "José café", ""]
)
def test_what_we_can_read_is_not_called_unreadable(reader, text):
    assert reader.read(text, MENU)["why"] != "unreadable"


# ---- H29: the customer's own words are not part of the address
WANTED = {"line1": "14 Lake Road", "landmark": "SBI", "pincode": "600040"}
WITH_WORDS = [
    "change address to 14 Lake Road near SBI 600040",
    "please update my address to 14 Lake Road near SBI 600040",
    "correct the address to 14 Lake Road, near SBI, 600040",
    "Please change my delivery address to 14 Lake Road near SBI 600040. Thanks",
    "14 Lake Road near SBI 600040 call before coming",
    "14 Lake Road near SBI call me before coming 600040",
    "14 Lake Road, near SBI please call when you reach, 600040",
    "14 Lake Road near SBI 600040 thank you",
    "address change karke 14 Lake Road near SBI 600040 kar do",
    "mera address badal do 14 Lake Road near SBI 600040",
    "address maathunga 14 Lake Road near SBI 600040",
    "मेरा पता बदल दो 14 Lake Road near SBI 600040",
    "முகவரியை மாத்துங்க 14 Lake Road near SBI 600040",
    "14 Lake Road near SBI 600040 aane se pehle call karna",
    "14 Lake Road near SBI 600040 varumbodhu call pannunga",
]


@pytest.mark.parametrize("text", WITH_WORDS)
@pytest.mark.parametrize("asked", [None, {"kind": "address", "missing": ["line1", "landmark", "pincode"]}])
def test_only_the_address_is_kept(reader, text, asked):
    out = reader.read(text, asked)
    assert "fix_address" in out["acts"]
    assert {k: out["address"][k] for k in WANTED} == WANTED


@pytest.mark.parametrize(
    "text, landmark",
    [("near the call centre", "the call centre"), ("near Thanks Bakery", "Thanks Bakery"), ("near SBI call before coming", "SBI")],
)
def test_a_landmark_keeps_its_name(reader, text, landmark):
    out = reader.read(text, {"kind": "address", "missing": ["landmark"]})
    assert out["address"]["landmark"] == landmark


# ---- H29: the address is saved as it was written
@pytest.mark.parametrize(
    "text, line1, landmark",
    [
        ("12 Lake Road, near Town Hall, 560001", "12 Lake Road", "Town Hall"),
        ("12 Lake Road, near to Tower Park, 560001", "12 Lake Road", "Tower Park"),
        ("12 Lake Road, near by Bakery Junction, 560001", "12 Lake Road", "Bakery Junction"),
        ("12 Lake Road, landmark Isha Centre, 560001", "12 Lake Road", "Isha Centre"),
        ("12 K.R. Road, near the bank, 560001", "12 K.R. Road", "the bank"),
        ("12 Dr. Rao Street, near the bank, 560001", "12 Dr. Rao Street", "the bank"),
        ("Flat 302. Near the bank. 560001", "Flat 302", "the bank"),
    ],
)
def test_an_address_keeps_all_its_letters(text, line1, landmark):
    out = details.extract(text)
    assert (out["line1"], out["landmark"], out["pincode"]) == (line1, landmark, "560001")
