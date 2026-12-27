"""Everyday phrases that hold a word like "stop" or "off", and real STOPs that are hard to see."""

import pytest

from nlu import details, harmless
from nlu.reader import Reader

RETURN = {"kind": "confirm", "pending": {"act": "refuse_delivery"}}
SLOT = {"kind": "confirm", "pending": {"act": "request_slot", "day": "FRI", "slot": "morning"}}
ADDRESS = {"kind": "address", "missing": ["line1", "landmark", "pincode"]}


@pytest.fixture(scope="module")
def reader():
    return Reader()


@pytest.mark.parametrize("text", [
    "my phone was off", "phone band tha", "फोन बंद था", "please try again", "send the link again", "near bus stop",
    "stop at the main gate please", "the driver did not stop here", "please message me before you come", "is this spam?",
    "why am I getting this message", "kaun ho tum", "நீங்க யாரு", "don't stop the delivery", "delivery band mat karo",
    "vara munnadi message pannunga", "gate band ho to bell bajana", "month end", "last friday", "before friday",
])  # fmt: skip
def test_everyday_words_never_silence_the_bot(reader, text):
    assert reader.read(text)["status"] not in ("stop", "pause")


@pytest.mark.parametrize("text", [
    "stop", "ЅТОР", "s.t.o.p", "s t o p", "s̶t̶o̶p̶", "sotp", "stop messaging me, my phone was off", "I am going to block you",
    "main tumhe block kar raha hu", "how many times do I have to say stop", "near bus stop. stop", "leave me alone",
    "my phone was off, unsubscribe", "don't message me", "please call me, and stop",
])  # fmt: skip
def test_a_real_stop_is_still_seen(reader, text):
    assert reader.read(text)["status"] in ("stop", "pause")


@pytest.mark.parametrize("text", ["12 Lake Road, near park, Pune 411001 stop", "12 Lake Road, stop messaging me, 411001"])
def test_a_stop_is_never_saved_as_part_of_an_address(reader, text):
    out = reader.read(text, ADDRESS)
    assert out["status"] in ("stop", "pause") and out["address"] is None


@pytest.mark.parametrize("text", [
    "yes please send", "haan bhej do", "ok come", "ok keep it", "ok de do", "seri anuppunga", "हाँ भेज दो", "சரி அனுப்புங்க",
])  # fmt: skip
def test_send_it_is_no_clear_yes_to_a_return(reader, text):
    assert "confirm" not in reader.read(text, RETURN)["acts"]


@pytest.mark.parametrize("text", ["mat karo", "book mat karo", "don't book", "மாத்துங்க", "time badlo", "I won't be home then"])
def test_not_this_time_is_a_no_and_no_stop(reader, text):
    assert reader.read(text, SLOT)["acts"] == ["deny"]


@pytest.mark.parametrize("text", ["ji", "जी", "यस", "சம்மதம்", "enaku ok"])
def test_short_yeses(reader, text):
    assert reader.read(text, SLOT)["acts"] == ["confirm"]
    assert reader.read(text, {"kind": "confirm", "pending": {}})["acts"] == []


@pytest.mark.parametrize("text", [
    "2 Stop Road, near Unsubscribe Cafe, Pune 411001", "7 Cancel Street, near No Return Bridge, Pune 411001",
    "5 Sunday Market, near Free Church, Pune 411001",
])  # fmt: skip
def test_the_names_in_a_whole_address_mean_nothing_else(reader, text):
    out = reader.read(text)
    assert (out["status"], out["acts"]) == ("ok", ["fix_address"])


@pytest.mark.parametrize("text, rejected", [("060004", "060004"), ("000000", "000000"), ("1234567", "1234567"), ("60004", "60004")])
def test_a_pincode_with_a_mistake_is_named_and_kept_out_of_the_street(text, rejected):
    e = details.extract(f"12 Lake Road, near the park, Pune {text}")
    assert (e["line1"], e["rejected"]) == ("12 Lake Road, Pune", rejected)


def test_address_parts():
    assert details.extract("12 Smt. Indira Marg, near temple, 560034")["line1"] == "12 Smt. Indira Marg"
    assert details.extract("No. 5, 2nd Cross, near park, 560034")["line1"] == "No. 5, 2nd Cross"
    assert details.extract("Pune 6OOO4O")["pincode"] == "600040"
    assert details.extract("not 600040 but 600042")["pincode"] == "600042"
    assert details.extract("600040 or 600042")["problem"] == "two pincodes"
    assert details.extract("12 Lake Road, 600040 ph 98765 43210")["line1"] == "12 Lake Road"
    assert details.extract("Rose Apartments, MG Road")["street"] == "Rose Apartments, MG Road"


def test_plain_leaves_hindi_and_tamil_alone():
    for text in ("क्षेत्र", "ஸ்ரீ நகர்", "नमस्ते", "M.G. Road"):
        assert harmless.plain(text) == text


@pytest.mark.parametrize("polite", ["please", "Pls,", "kindly", "कृपया", "प्लीज़", "தயவுசெய்து", "ப்ளீஸ்"])
def test_please_is_not_part_of_the_address(polite):
    found = details.extract(f"{polite} 14 lake road, near the water tank, 560038")
    assert (found["line1"], found["landmark"]) == ("14 lake road", "the water tank")
