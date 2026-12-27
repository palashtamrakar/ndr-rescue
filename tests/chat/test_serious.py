"""Which messages are reports that a person must read at once (H6). All sentences are invented."""

import pytest

from chat import serious

REPORTS = {
    "safety": [
        "your rider misbehaved with our neighbour", "the delivery man threatened me", "the driver hit me",
        "delivery guy was drunk", "he was very rude and abusive", "the rider pushed my father", "I am being harassed",
        "delivery wale ne badtameezi ki", "driver ne mujhe mara", "usne gaali di", "delivery boy ne dhamki di",
        "डिलीवरी वाले ने बदतमीज़ी की", "ड्राइवर ने मुझे मारा", "उसने धमकी दी",
        "டெலிவரி பையன் மிரட்டினான்", "டிரைவர் என்னை அடிச்சான்", "delivery aal mirattinaan", "driver ennai adichaan",
    ],
    "fraud": [
        "the delivery boy asked me for my OTP", "he wanted my card details", "someone asked for my upi pin",
        "I was cheated", "this is a fraud company", "you are scammers", "the driver stole my parcel",
        "he asked for extra money", "delivery wale ne otp manga", "mere saath fraud hua", "extra paise maang raha tha",
        "मुझसे ओटीपी माँगा", "मेरे साथ धोखा हुआ", "என்னிடம் OTP கேட்டார்", "என்னை ஏமாத்திட்டாங்க", "otp kettaan", "parcel thirudittaan",
    ],
    "legal": [
        "I will take legal action against you", "I will go to the police", "see you in consumer court", "my lawyer will call",
        "main police me jaunga", "FIR karunga", "I will file a case", "main case kar dunga", "मैं पुलिस में शिकायत करूंगा", "போலீஸ்ல புகார் கொடுப்பேன்", "police kitta poven",
    ],
    "damage": [
        "the box was open and items were missing", "parcel was damaged", "I got an empty box", "the seal was broken",
        "wrong item was delivered", "packet phata hua tha", "dabba khali tha", "saman toota hua hai",
        "पार्सल टूटा हुआ था", "डिब्बा खाली था", "பார்சல் உடைஞ்சிருக்கு", "பாக்ஸ் காலியா இருந்தது", "parcel udanju irundhuchu",
    ],
    "money": [
        "money was deducted twice", "I paid two times", "amount debited but no parcel", "I have not received my refund",
        "paise kat gaye", "paisa do baar kata", "refund nahi mila", "मेरे पैसे कट गए", "रिफंड नहीं मिला",
        "பணம் ரெண்டு தடவை கட் ஆயிடுச்சு", "panam rendu thadavai cut aachu", "refund varala",
    ],
}  # fmt: skip
HARMLESS = [
    "you idiots", "this is useless service", "hello", "tomorrow evening", "deliver near the police station",
    "opposite the high court", "in case Karthik is at home", "it is a phone case", "near Police Colony", "14 Court Road", "please open the box before delivery", "I am at home, he can come",
    "will the driver call me", "the driver did not come", "I will pay cash", "how much money do I have to pay", "is the parcel safe",
    "do not leave it open", "it is not damaged", "if it is damaged I will not take it", "man, this is late", "the delivery boy was good",
    "can I pay online", "I have not paid yet", "send my order", "I don't want it", "return it", "cash is ready", "call me",
    "घर पर कोई नहीं था", "कल शाम को भेजो", "நாளை மாலை வாங்க", "kal shaam ko bhej do", "naalai maalai vaanga", "driver ko bolo call kare",
    "I hit the wrong button", "are you a real person?", "क्या आप असली इंसान हैं", "my child is sick", "beat the traffic and come early", "Flat 5, Coral Court, Hill Road",
    "main road se left, fir teesra ghar", "bhai cancel maar do", "where is my refund", "I want my money back", "paise wapas karo",
    "பணம் கட்டுறதுக்கு லிங்க் அனுப்புங்க", "ஆன்லைனில் பணம் கட்டுகிறேன்", "delivery ka plan kya hai", "thittam enna",
]  # fmt: skip


@pytest.mark.parametrize("kind, text", [(k, t) for k, texts in REPORTS.items() for t in texts])
def test_a_report(kind, text):
    assert serious.kind(text) == kind


@pytest.mark.parametrize("text", HARMLESS)
def test_not_a_report(text):
    assert serious.kind(text) is None and not serious.is_it_real(text)


@pytest.mark.parametrize(
    "text",
    ["is this a scam", "is this real?", "are you a fraud?", "Is this message genuine?", "scam?", "kya ye fraud hai?", "ye asli hai kya",
     "क्या यह असली है", "இது உண்மையா?", "idhu unmaiya?", "is this a real message or a scam?"],
)  # fmt: skip
def test_a_doubt_about_us_is_a_question(text):
    assert serious.is_it_real(text) and serious.kind(text) is None


def test_a_curly_apostrophe_and_capitals_change_nothing():
    assert serious.kind("THE DRIVER HIT ME") == "safety" and serious.kind("It’s a scam") == "fraud"
