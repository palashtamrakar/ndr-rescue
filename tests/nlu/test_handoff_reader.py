"""A yes must be a yes: returns, refusals that were never said, and a yes with a condition (reviews/handoff_review.md)."""

import nlu_scoring as score
import pytest

from nlu.reader import Reader

EVENING = {"kind": "confirm", "pending": {"act": "request_slot", "day": "TOMORROW", "slot": "evening"}}
ADDRESS = {"kind": "confirm", "pending": {"act": "fix_address"}}


@pytest.fixture(scope="module")
def reader():
    return Reader()


# ---- H1: the answer to "Shall I return it?"
NOT_A_YES = [
    "why return", "how to return", "return what", "who asked for return", "is it free to return?",
    "is it free to return", "what if I return it", "should I return it", "do I have to return it",
    "when will return happen", "return means what", "are there return charges", "will I get my money back if I return",
    "yes I will take it", "ok I will take the parcel", "yes we will take it", "yes send it to me",
    "yes send it again", "ok send it home", "yes but why return",
    "cancel the return", "please cancel my return", "yes cancel the return", "undo the return",
    "return kyun", "return kaise karu", "wapas kyu bhejna", "return ka paisa kitna lagega", "agar return kiya to",
    "haan le lunga", "haan main le lunga", "haan mujhe bhej do", "return cancel karo", "return cancel kar do",
    "वापस क्यों", "रिटर्न कैसे करूं", "हाँ ले लूँगा", "रिटर्न कैंसल करो", "हाँ मुझे भेज दो",
    "ஏன் ரிட்டர்ன்", "ரிட்டர்ன் எப்படி", "சரி நான் வாங்கிக்கிறேன்", "ரிட்டர்ன் கேன்சல் பண்ணுங்க", "ரிட்டர்ன் பண்ணணுமா",
    "ok bring it", "ok send it", "haan le aao", "en return pannanum", "eppadi return panradhu", "aama naan vaangikiren", "seri eduthukiren",
    "return cancel pannunga", "return pannanuma",
]  # fmt: skip
A_YES = [
    "yes", "ok", "yes please", "yes return it", "return it", "yes, please return the parcel", "send it back",
    "yes send it back", "take it back", "cancel the order and return it",
    "haan", "haan wapas kar do", "wapas bhej do", "return kar do", "haan bhej do",
    "हाँ", "हाँ वापस कर दो", "वापस भेज दो",
    "ஆமா", "ஆமா ரிட்டர்ன் பண்ணுங்க", "aama", "aama return pannunga", "return pannidunga",
]  # fmt: skip


@pytest.mark.parametrize("text", NOT_A_YES)
def test_a_question_or_a_wish_to_keep_it_is_not_a_yes_to_a_return(reader, text):
    assert "confirm" not in reader.read(text, score.RETURN)["acts"]


@pytest.mark.parametrize("text", A_YES)
def test_a_clear_yes_to_a_return_still_counts(reader, text):
    assert reader.read(text, score.RETURN)["acts"] == ["confirm"]


def test_do_not_return_it_keeps_the_parcel(reader):
    assert reader.read("dont return it", score.RETURN)["acts"] == ["deny"]


@pytest.mark.parametrize(
    "text", ["cancel the return", "return cancel karo", "रिटर्न कैंसल करो", "ரிட்டர்ன் கேன்சல் பண்ணுங்க", "return cancel pannunga"]
)
def test_cancel_the_return_is_never_a_wish_to_return(reader, text):
    out = reader.read(text)
    assert (out["status"], out["why"]) == ("unsure", "cancel_what")


@pytest.mark.parametrize("text", ["cancel and return my order", "cancel karke wapas bhej do"])
def test_cancel_and_return_is_still_a_refusal(reader, text):
    assert reader.read(text)["acts"] == ["refuse_delivery"]


# ---- H28: "I did not refuse"
NEVER_REFUSED = [
    "I never said I don't want it", "I didn't say I don't want it", "I did not say no to the parcel",
    "I never refused", "I didn't refuse the parcel", "who said I don't want it",
    "maine mana nahi kiya tha", "maine kabhi mana nahi kiya", "maine nahi kaha ki nahi chahiye",
    "maine nahi bola ki parcel nahi chahiye", "maine return nahi bola",
    "मैंने मना नहीं किया था", "मैंने नहीं कहा कि नहीं चाहिए",
    "நான் வேண்டாம்னு சொல்லவே இல்ல", "நான் வேண்டாம்னு சொல்லல",
    "vendam nu naan sollala", "naan venamnu sollave illa", "naan cancel pannala",
    "no need to come today", "no need to deliver tomorrow",
    "aaj aane ki zaroorat nahi hai", "आज आने की ज़रूरत नहीं", "இன்னைக்கு வர வேண்டாம்", "innaiku vara vendam",
]  # fmt: skip
REFUSED = [
    "I don't want it", "cancel it", "mana kar do", "I said I don't want it", "I told you I don't want it",
    "maine kaha nahi chahiye", "maine order nahi kiya", "I never ordered this", "maine mana kiya tha", "no need",
    "venam nu sonnen", "vendam", "no need to come",
]  # fmt: skip


@pytest.mark.parametrize("text", NEVER_REFUSED)
def test_a_denied_refusal_is_not_a_refusal(reader, text):
    assert "refuse_delivery" not in reader.read(text)["acts"]


@pytest.mark.parametrize("text", REFUSED)
def test_a_real_refusal_still_is_one(reader, text):
    assert reader.read(text)["acts"] == ["refuse_delivery"]


# ---- H19: a yes with a condition the courier cannot keep
OPEN_BUT = [
    "yes but", "ok but", "Sure, but", "yes, but...", "yes however", "haan lekin", "haan par", "theek hai par", "ji magar",
    "हाँ लेकिन", "हाँ पर", "ठीक है मगर", "ஆமா ஆனா", "சரி ஆனால்", "aama aana", "seri aana", "aamaam aanal",
]  # fmt: skip
PLAIN = ["haan time par bhej do", "haan kal shaam ko aana", "haan kal shaam par theek hai", "yes that is right"]


@pytest.mark.parametrize("text", OPEN_BUT)
@pytest.mark.parametrize("asked", [EVENING, score.RETURN, ADDRESS], ids=["book", "return", "address"])
def test_yes_but_is_never_a_plain_yes(reader, text, asked):
    assert "confirm" not in reader.read(text, asked)["acts"]


@pytest.mark.parametrize("text", PLAIN)
def test_words_that_only_look_like_but_do_not_spoil_a_yes(reader, text):
    assert reader.read(text, EVENING)["acts"] == ["confirm"]


CONDITION = [
    "yes but after 8 pm", "ok but before 6 pm", "yes after 9 pm only", "ok but come after 7", "yes, 8 pm",
    "yes evening after 8", "yes but not before 7", "ok, but come by 6", "yes by 7 pm", "yes but after office",
    "haan 8 baje ke baad", "haan lekin 7 baje se pehle", "haan shaam 7 baje",
    "हाँ लेकिन 8 बजे के बाद", "சரி ஆனா 8 மணிக்கு மேல", "ok aana 8 mani ku mela",
]  # fmt: skip


@pytest.mark.parametrize("text", CONDITION)
def test_a_yes_with_a_condition_is_not_a_plain_yes(reader, text):
    assert "confirm" not in reader.read(text, EVENING)["acts"]


@pytest.mark.parametrize(
    "text",
    ["yes", "yes tomorrow evening", "yes, only evening", "haan kal shaam", "हाँ कल शाम", "ஆமா நாளை மாலை", "aama naalai maalai"],
)
def test_a_yes_that_repeats_the_time_still_books(reader, text):
    assert reader.read(text, EVENING)["acts"] == ["confirm"]
