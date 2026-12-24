"""Short first replies and thank-yous."""

import pytest

from chat import words
from fakes.reader import reading


@pytest.mark.parametrize(
    "text,language",
    [("kal shaam", "hinglish"), ("haan", "hinglish"), ("Ghar ka number missing tha. Flat 12, Lotus Residency", "hinglish"), ("Naalai maalai", "tanglish"), ("yes", None),
     ("tomorrow evening", None), ("kal maalai", None), ("I want a sari", None), ("1", None)],
)  # fmt: skip
def test_roman_language(text, language):
    assert words.roman_language(text) == language


@pytest.mark.parametrize("text", ["நன்றி", "நன்றி!", "Nandri 🙏", " thank you. ", "धन्यवाद"])
def test_thanks(text):
    assert words.is_thanks(text)


@pytest.mark.parametrize("text", ["no thanks", "stop", "thanks but stop messaging me", "நன்றி வேண்டாம்"])
def test_not_just_thanks(text):
    assert not words.is_thanks(text)


def test_a_first_short_hinglish_reply_is_answered_in_hinglish(chat, ctx):
    ctx.reader.script["kal shaam"] = reading(
        acts=["request_slot"], day="TOMORROW", slot="evening", language="en"
    )
    c = chat(preferred_language=None)
    assert "Haan ya Nahi" in c.text("kal shaam") and c.row["language"] == "hinglish"


def test_a_known_language_is_kept(chat, ctx):
    ctx.reader.script["haan"] = reading(acts=["confirm"], language="en")
    c = chat(preferred_language="en")
    c.say("haan")
    assert c.row["language"] == "en"


def test_a_tamil_thank_you_is_not_a_stop(chat, ctx):
    ctx.reader.script["நன்றி"] = reading(status="pause", stop_hint=True, language="ta")
    c = chat(preferred_language="ta")
    assert c.say("நன்றி").messages and not c.row["stop_check"]
    ctx.reader.script["blorp"] = reading(status="pause", stop_hint=True)
    assert not c.say("blorp").messages and c.row["stop_check"]


def test_the_pincode_check_is_on_the_timeline_of_this_chat(chat, ctx, monkeypatch):
    asked = []
    real = ctx.courier.check_pincode
    monkeypatch.setattr(ctx.courier, "check_pincode", lambda *a: asked.append(a[3]) or real(*a))
    address = {
        "line1": "Flat 4",
        "landmark": "temple",
        "pincode": "411002",
        "rejected": None,
        "problem": None,
    }
    ctx.reader.script["my address"] = reading(acts=["fix_address"], address=address)
    c = chat()
    c.say("my address")
    assert asked == [c.cid]
