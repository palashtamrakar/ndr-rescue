"""Who hears that a person will answer also hears when the desk is open. No text promises when the answer comes."""

import re
from datetime import time

import pytest

from chat import templates
from chat.engine import S
from chat.templates import FILES, HANDOVER, Facts

HOURS = (time(8), time(21))


@pytest.mark.parametrize("lang", FILES)
@pytest.mark.parametrize("key", sorted(HANDOVER))
def test_the_hours_follow_every_line_about_the_desk(lang, key):
    text, _ = templates.render((lang,), (S(key),), None, Facts(hours=HOURS))
    last = text.splitlines()[-1]
    assert "8" in last and "9" in last and "{" not in text
    assert not re.search(r"minute|hour|soon|मिनट|घंट|जल्द|ghante|jaldi|நிமிட|மணி நேர|விரைவ|nimisham", text, re.I)


def test_every_text_that_names_the_team_is_on_the_list():
    named = {k for k, v in FILES["en"].TEXT.items() if re.search(r"\b[Oo]ur team\b", v)}
    assert named - HANDOVER == {"desk_hours", "status_checking", "page_team", "page_call_wait", "page_call_on",
                                "page_call_missed", "call_noted", "call_told", "i_am_a_bot"}  # fmt: skip


@pytest.mark.parametrize(
    "lang, opens, closes",
    [("en", "8 am", "9 pm"), ("hi", "सुबह 8 बजे", "रात 9 बजे"), ("hinglish", "subah 8 baje", "raat 9 baje"),
     ("ta", "காலை 8 மணி", "இரவு 9 மணி"), ("tanglish", "kaalai 8 mani", "iravu 9 mani")],
)  # fmt: skip
def test_the_clock_in_every_language(lang, opens, closes):
    assert (templates.clock(lang, HOURS[0]), templates.clock(lang, HOURS[1])) == (opens, closes)
    assert "8:30" in templates.clock(lang, time(8, 30)) and "12" in templates.clock(lang, time(12))


def test_a_customer_who_asks_for_a_person_hears_the_hours(chat):
    c = chat()
    assert "every day from 8 am to 9 pm" in c.text("talk to a person")
