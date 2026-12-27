"""The ways to answer that the customer's page draws: the table of times, the form for the address, the language.
Each only sends a text that a customer could type, so the reader must understand every one of them."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from chat import slip, templates, words
from core import conversations, dates
from core.app import create_app
from core.clock import IST
from core.types import SLOTS
from fakes.reader import reading
from nlu.reader import Reader

LANGS = list(templates.FILES)


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        yield client


@pytest.fixture(scope="module")
def reader():
    return Reader()


def page(web, c) -> dict:
    return web.get(f"/api/chat/{c.row['public_token']}/messages").json()


def choose(web, c, language):
    return web.post(f"/api/chat/{c.row['public_token']}/language", json={"language": language})


# ---- Times
@pytest.mark.parametrize("language", LANGS)
def test_the_reader_understands_every_time_in_the_table(reader, language):
    """Every label that can stand in the table, on every weekday, against the questions it can answer."""
    for n in range(7):
        now = datetime(2026, 12, 21, 7, 0, tzinfo=IST) + timedelta(days=n)
        today = now.date()
        for day, slots in dates.table(now):
            for slot in slots:
                asked = (
                    {"kind": "choice", "options": [{"act": "request_slot"}, {"act": "refuse_delivery"}]},
                    {"kind": "day"},
                    {"kind": "slot", "day": dates.to_token(day, today)},
                )
                for q in asked:
                    r = reader.read(templates.when(language, day, slot), q, language)
                    found = (r["status"], r["acts"], dates.resolve(r["day"], today), r["slot"])
                    assert found == ("ok", ["request_slot"], day, slot), (now, day, slot, q)


def test_the_table_holds_what_can_be_booked_and_nothing_else():
    saturday = datetime(2026, 12, 26, 13, 30, tzinfo=IST)
    table = dates.table(saturday)
    assert [d.day for d, _ in table] == [26, 28, 29]  # no Sunday
    assert table[0][1] == {"morning": False, "afternoon": False, "evening": True}
    for day, slots in table:
        assert slots == {s: dates.check(day, s, saturday) is None for s in SLOTS}


def test_a_time_from_the_table_is_read_back_and_only_a_yes_books_it(web, ctx, chat):
    c = chat()
    ask = page(web, c)["ask"]
    assert ask["kind"] == "times" and ask["seq"] == page(web, c)["messages"][-1]["seq"]
    # The numbered choices with a time are replaced, and so is "another day or time". The hook still gets them all
    assert ask["instead"] == ["1", "2", "3"] and [o["send"] for o in c.sent()[0]["options"]] == ["1", "2", "3"]
    free = [t for row in ask["rows"] for t in row["times"] if t]
    assert len(free) > 3 and [m["send"] for m in ask["more"]] == ["Pay online", "Return the parcel", "Talk to a person"]


def test_the_ways_to_answer_go_when_nobody_reads_them(web, ctx, chat):
    c = chat()
    c.take()
    assert page(web, c)["ask"] is None
    c = chat()
    ctx.reader.script["hm"] = reading("pause", stop_hint=True)
    c.say("hm")
    assert page(web, c)["ask"] is None
    c = chat()
    c.say("STOP")
    assert page(web, c)["ask"] is None and page(web, c)["help"] is None


def test_the_read_back_has_buttons_that_say_what_they_do(web, chat):
    c = chat()
    c.say("1")
    p = page(web, c)
    assert (p["ask"]["kind"], p["ask"]["yes"], p["ask"]["no"]) == ("confirm", "Yes, book it", "No, change it")
    assert [o["send"] for o in p["messages"][-1]["options"]] == ["Yes, correct", "No"]  # what is sent stays
    c.say("Yes, correct")
    p = page(web, c)
    assert p["ask"] is None and p["help"] == {"label": "Something is wrong? Talk to a person", "send": "Talk to a person"}


# ---- The address
HOMES = (
    ("14 MG Road", "Water tank", "411001"),
    ("Flat 3B, Rose Residency", "City Mall", "411001"),
    ("H.No. 7-1/22, 3rd Cross", "SBI bank", "560034"),
    ("मकान 12, गांधी नगर", "शिव मंदिर", "411001"),
    ("15, காந்தி தெரு", "முருகன் கோவில்", "600017"),
)


@pytest.mark.parametrize("home", HOMES)
def test_the_reader_takes_the_form_apart_again(reader, home):
    """However many of the three boxes the form shows. chat.js puts the text together in the same way."""
    parts = dict(zip(("line1", "landmark", "pincode"), home, strict=True))
    for shown in range(1, 8):
        said = {k: v for n, (k, v) in enumerate(parts.items()) if shown >> n & 1}
        text = ", ".join(f"near {v}" if k == "landmark" else v for k, v in said.items())
        r = reader.read(text, {"kind": "address", "missing": list(said)}, "en")
        assert r["status"] == "ok" and {k: r["address"][k] for k in said} == said, text


def test_the_form_asks_only_for_what_is_missing(web, ctx, chat):
    c = chat(reason_code="ADDRESS_ISSUE")
    ask = page(web, c)["ask"]
    assert ask["kind"] == "address" and [p["part"] for p in ask["parts"]] == ["line1", "landmark", "pincode"]


# ---- What stands on the page once
@pytest.mark.parametrize("language", LANGS)
def test_the_first_message_does_not_say_the_label_again(web, chat, language):
    c = chat(preferred_language=language)
    text = page(web, c)["messages"][0]["text"]
    t = templates.FILES[language].TEXT
    assert text == t["ask_slot"] and c.row["awb"][-4:] in c.sent()[0]["body"]  # what was sent is whole


def test_a_message_of_nothing_but_the_label_stays():
    facts = templates.Facts(brand="boAt", item="Headphones", last4="0001")
    text = templates.line("en", "opener", facts)
    assert slip.without_label(text, facts, {"reason_code": ""}) == text


# ---- The language
def test_the_language_button_changes_the_page_and_asks_once_more(web, ctx, chat):
    c = chat()
    before = page(web, c)
    assert choose(web, c, "hi").status_code == 200
    after = page(web, c)
    assert after["language"] == "hi" and after["text"]["send"] != before["text"]["send"]
    assert [m["from"] for m in after["messages"]] == ["bot", "bot"]  # no message of the customer
    assert after["messages"][-1]["text"] == templates.FILES["hi"].TEXT["ask_slot"] and after["ask"]["kind"] == "times"
    assert choose(web, c, "hi").status_code == 200 and len(page(web, c)["messages"]) == 2  # the same again: nothing


def test_a_read_back_is_still_good_in_the_new_language(web, ctx, chat):
    c = chat()
    c.say("1")
    choose(web, c, "ta")
    assert ctx.courier.writes == []
    c.say(page(web, c)["messages"][-1]["options"][0]["send"])
    assert len(ctx.courier.writes) == 1 and c.row["phase"] == "BOOKED"


def test_a_new_language_never_breaks_a_silence(web, ctx, chat):
    ctx.reader.script["hm"] = reading("pause", stop_hint=True)
    for text in ("STOP", "hm"):
        c = chat()
        c.say(text)
        sent = len(c.sent())
        assert choose(web, c, "hi").status_code == 200
        assert len(c.sent()) == sent and page(web, c)["language"] == "hi"
    c = chat()
    c.take()
    sent = len(c.sent())
    choose(web, c, "hi")
    assert len(c.sent()) == sent


def test_the_language_cannot_be_used_to_fill_the_chat(web, chat):
    c = chat()
    codes = [choose(web, c, lang).status_code for lang in ("hi", "en", "ta", "en", "hi", "en", "ta")]
    assert codes[:5] == [200] * 5 and codes[5:] == [429] * 2
    assert choose(web, c, "fr").status_code == 422


@pytest.mark.parametrize(
    ("text", "language"),
    [("हिंदी", "hi"), ("हिन्दी में", "hi"), ("Hindi please", "hi"), ("தமிழ்", "ta"), ("Tamil", "ta"), ("English only", "en")],
)
def test_the_name_of_a_language_is_a_wish_for_it(web, ctx, chat, reader, text, language):
    ctx.reader = reader
    c = chat(preferred_language="hinglish")
    assert c.say(text).action_taken == "answered"
    assert c.row["language"] == language and not c.row["stop_check"]
    assert page(web, c)["ask"]["kind"] == "times"


def test_more_than_the_name_of_a_language_is_left_to_the_reader():
    for text in ("मैसेज बंद करो", "stop hindi messages", "no english", "Hindi mat bhejo", "हिंदी बंद करो", "1", "English or Hindi?"):
        assert words.named_language(text) is None, text


def test_a_named_language_after_a_booking_is_no_change(ctx, chat, reader):
    ctx.reader = reader
    c = chat()
    with ctx.db.tx() as conn:
        conversations.update(conn, c.cid, phase="RETURNING")
    c.say("Hindi")
    assert c.row["phase"] == "RETURNING" and c.row["language"] == "hi"
