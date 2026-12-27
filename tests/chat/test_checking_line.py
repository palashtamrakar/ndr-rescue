"""During a silent pause the page says that somebody is looking. It is a line on the page, not a message."""

import pytest
from fastapi.testclient import TestClient

from chat.templates import FILES
from core.app import create_app
from fakes.reader import reading


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        yield client


@pytest.mark.parametrize("lang", FILES)
def test_a_pause_shows_on_the_page_and_sends_nothing(web, ctx, chat, lang):
    c = chat(preferred_language=lang)
    ctx.reader.script["hm"] = reading("pause", stop_hint=True, language=lang)
    before = len(c.sent())
    assert c.say("hm").action_taken == "paused"
    state = web.get(f"/api/chat/{c.row['public_token']}/messages").json()["parcel"]["state"]
    assert state["colour"] == "amber" and state["text"] == FILES[lang].TEXT["status_checking"]
    assert len(c.sent()) == before


def test_the_line_goes_when_a_person_has_the_chat(web, ctx, chat):
    c = chat()
    ctx.reader.script["hm"] = reading("pause", stop_hint=True)
    c.say("hm")
    c.take()
    state = web.get(f"/api/chat/{c.row['public_token']}/messages").json()["parcel"]["state"]
    assert state["colour"] == "blue" and state["headline"] == "Our team will reply to you here"
