"""The customer's page and its two calls."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import messages
from core.app import create_app

WEB = Path(__file__).parents[2] / "src" / "chat" / "web"


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        yield client


def test_the_page(web, chat):
    c = chat()
    r = web.get(f"/c/{c.row['public_token']}")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert c.row["awb"] not in r.text and "boAt" not in r.text
    for name in re.findall(r'(?:href|src)="(/[^"]+)"', r.text):
        assert web.get(name).status_code == 200
    assert web.get("/c/wrong").status_code == 404 and web.get("/chat-web/chat.html").status_code == 404


def test_a_chat_through_the_page(web, ctx, chat):
    c = chat()
    url = f"/api/chat/{c.row['public_token']}/messages"
    r = web.get(url).json()
    assert r["brand"] == "boAt" and r["text"]["send"] == "Send"
    opener = r["messages"][0]
    assert opener["from"] == "bot" and [o["send"] for o in opener["options"]] == ["1", "2", "3"]
    for text in ("1", "Yes, correct"):
        assert web.post(url, json={"text": text, "client_id": f"id-{text[0]}"}).json() == {"ok": True}
    new = web.get(url, params={"after": opener["seq"]}).json()["messages"]
    assert [m["from"] for m in new] == ["customer", "bot", "customer", "bot"]
    assert new[0]["client_id"] == "id-1" and "Booked" in new[-1]["text"] and new[-1]["options"] is None
    assert len(ctx.courier.writes) == 1


def test_the_page_never_shows_an_operators_name(web, ctx, chat):
    c = chat()
    c.take()
    with ctx.db.tx() as conn:
        messages.send(conn, c.cid, "Hello", ctx.clock.now(), sender="human:Fatima")
    r = web.get(f"/api/chat/{c.row['public_token']}/messages")
    assert r.json()["messages"][-1]["from"] == "team" and "Fatima" not in r.text


def test_bad_calls(web, chat):
    url = f"/api/chat/{chat().row['public_token']}/messages"
    assert web.get("/api/chat/wrong/messages").status_code == 404
    assert web.post("/api/chat/wrong/messages", json={"text": "hi"}).status_code == 404
    assert web.post(url, json={"text": "  "}).status_code == 422
    assert web.post(url, json={"text": "hi", "client_id": "<b>"}).status_code == 422
    assert web.get(url, params={"after": 10**12}).json()["messages"] == []


def test_the_page_uses_no_outside_files_and_never_inserts_html():
    js, page, css = ((WEB / n).read_text() for n in ("chat.js", "chat.html", "chat.css"))
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", js)
    assert (
        "//" not in re.sub(r"<svg.*?</svg>", "", page, flags=re.S)
        and "url(" not in css
        and "@import" not in css
    )
