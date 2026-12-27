"""Every language says the same things, and none of them promises money."""

import re
import string
from datetime import date, datetime

import pytest

from chat import questions, templates
from chat.engine import S
from chat.templates import FILES, Facts
from core import dates
from core.clock import IST
from core.types import LANGS, Question, QuestionOption

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=IST)
FACTS = Facts("boAt", "Trimmer", "4821", 1649, True, "friendly")
MONEY = re.compile(
    r"\bpaid\b|refund|discount|cash ?back|\bfree\b|\boffer(?:s|ed)?\b(?! that)|compensat|coupon|voucher|waive|muft|chhoot|"
    r"paisa wapas|paise wapas|rupaye wapas|ilavas|thallupadi|panam thirumba|रिफ़?ंड|छूट|मुफ़?्त|निःशुल्क|कैशबैक|"
    r"पैसे वापस|भुगतान हो गया|தள்ளுபடி|இலவச|ரீஃபண்ட்|பணம் திரும்ப|பணம் செலுத்தப்பட்டது",
    re.I,
)


def fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def test_there_is_a_file_for_every_language():
    assert set(FILES) == set(LANGS)


@pytest.mark.parametrize("lang", LANGS)
def test_same_names_and_same_fields(lang):
    en, other = FILES["en"], FILES[lang]
    assert list(other.TEXT) == list(en.TEXT)
    assert {k: fields(v) for k, v in other.TEXT.items()} == {k: fields(v) for k, v in en.TEXT.items()}
    assert set(other.SLOTS) == set(en.SLOTS) and set(other.PARTS) == set(en.PARTS)
    assert len(other.DAYS) == 7 and len(other.MONTHS) == 12 and all(v.strip() for v in other.TEXT.values())


@pytest.mark.parametrize("lang", LANGS)
def test_no_template_promises_money(lang):
    for key, text in FILES[lang].TEXT.items():
        assert not MONEY.search(text), key


@pytest.mark.parametrize("lang", LANGS)
def test_scripts_are_not_mixed_up(lang):
    script = {"hi": r"[\u0900-\u097f]", "ta": r"[\u0b80-\u0bff]"}.get(lang)
    for key, text in FILES[lang].TEXT.items():
        if script and fields(text) != {"a", "b"} and re.sub(r"[\W\d]|\{\w+\}", "", text):
            assert re.search(script, text) or key in ("day", "when", "goods_item"), key
        elif not script:
            assert not re.search(r"[\u0900-\u0dff]", text), key


@pytest.mark.parametrize("lang", LANGS)
def test_every_template_can_be_filled_in(lang):
    samples = {
        "when": (date(2026, 12, 24), "evening"), "day": date(2026, 12, 24), "last": date(2026, 12, 26), "slot": "evening",
        "count": 3, "missing": ("line1", "landmark", "pincode"),
        "hour": "8", "part": "am", "opens": "8 am", "closes": "9 pm",
        "pincode": "560038", "line1": "14 {x} Street", "landmark": "tank", "link": "https://pay.example/1",
    }  # fmt: skip
    known = {"goods", "parcel", "amount", "last4"}
    for key, text in FILES[lang].TEXT.items():
        if key in ("day", "when", "and", "or", "parcel_cash", "goods_item", "goods_brand"):
            continue
        out = templates.line(lang, key, FACTS, {k: samples[k] for k in fields(text) - known})
        assert out and "None" not in out and not re.search(r"\{(?!x\})", out)


@pytest.mark.parametrize("lang", LANGS)
def test_a_read_back_has_the_weekday_the_date_and_the_slot(lang):
    q = Question("confirm", date=date(2026, 12, 24), slot="evening")
    text, buttons = templates.render((lang,), (S("readback_slot", when=(q.date, q.slot)),), q, FACTS)
    f = FILES[lang]
    assert all(x in text for x in (f.DAYS[3], "24", f.MONTHS[11], f.SLOTS["evening"]))
    assert [b["send"] for b in buttons] == [f.TEXT["send_yes"], f.TEXT["send_no"]]


def test_choices_are_numbered_and_buttons_send_the_number():
    q = questions.offer(NOW, dates.SLOT_STARTS)
    text, buttons = templates.render(("en",), (S("ask_slot"),), q, FACTS)
    assert text.splitlines()[1:4] == [
        "1. Thursday 24 December, evening", "2. Friday 25 December, morning", "3. Another day or time",
    ]  # fmt: skip
    assert [b["send"] for b in buttons] == ["1", "2", "3"]


def test_two_languages_in_one_message():
    q = questions.offer(NOW, dates.SLOT_STARTS)
    text, buttons = templates.render(("en", "ta"), (S("ask_slot"),), q, FACTS)
    assert text.count("1. ") == 2 and buttons[0]["label"].count(" / ") == 1


def test_days_and_times_are_numbered_like_every_other_list():
    q = questions.which_time(date(2026, 12, 24), NOW, dates.SLOT_STARTS)
    text, buttons = templates.render(("hinglish",), (), q, FACTS)
    assert [(b["label"], b["send"]) for b in buttons] == [("Subah", "1"), ("Dopahar", "2"), ("Shaam", "3")]
    assert text.splitlines()[:3] == ["1. Subah", "2. Dopahar", "3. Shaam"]
    _, buttons = templates.render(("en",), (), questions.which_day(None, NOW, dates.SLOT_STARTS), FACTS)
    assert [b["label"] for b in buttons] == [
        "Wednesday 23 December", "Thursday 24 December", "Friday 25 December", "Saturday 26 December",
    ]  # fmt: skip


def test_tone_changes_only_the_opener_and_the_closing():
    formal = Facts("boAt", "Trimmer", "4821", 1649, True, "formal")
    different = {
        k for k in [*FILES["en"].TEXT, "opener", "closing"]
        if not fields(FILES["en"].TEXT.get(k, "")) - {"goods", "parcel", "amount", "last4"}
        and templates.line("en", k, FACTS) != templates.line("en", k, formal)
    }  # fmt: skip
    assert different == {"opener", "closing"}


def test_a_missing_brand_item_or_link():
    assert "your parcel" in templates.line("en", "opener", Facts(last4="4821"))
    assert "your Plum order" in templates.line("en", "opener", Facts(brand="Plum"))
    assert templates.line("en", "done_payment", FACTS, {"link": None}) == "Payment link sent."
    assert "₹1,649" in templates.line("en", "tip_cash", FACTS)


def test_the_words_of_a_choice_are_its_number_in_any_language():
    q = Question("choice", (QuestionOption("request_slot"), QuestionOption("refuse_delivery")))
    assert templates.option_number(" I STILL want it. ", q) == 1
    assert templates.option_number("பார்சலைத் திருப்பி அனுப்ப", q) == 2
    assert (
        templates.option_number("I do not want it", q) is None
        and templates.option_number("Yes", None) is None
    )
