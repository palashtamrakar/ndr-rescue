"""The customer's page and its two calls."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chat import slip, templates
from core import conversations, messages
from core.app import create_app

SRC = Path(__file__).parents[2] / "src"
WEB, LOOK = SRC / "chat" / "web", SRC / "core" / "web" / "look.css"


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
    assert r["parcel"]["goods"] == "boAt Trimmer" and r["text"]["send"] == "Send"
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
    css += LOOK.read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", js)
    assert (
        "//" not in re.sub(r"<svg.*?</svg>", "", page, flags=re.S)
        and set(re.findall(r"url\((.*?)\)", css)) == {'"/anek-latin.woff2"', '"/anek-latin-ext.woff2"'}  # our own font
        and "@import" not in css
    )


def test_the_font_is_ours_and_the_page_may_use_it(web, chat):
    page = web.get(f"/c/{chat().row['public_token']}")
    assert "font-src 'self'" in page.headers["content-security-policy"]
    for name in ("anek-latin.woff2", "anek-latin-ext.woff2"):
        r = web.get(f"/{name}")
        assert r.status_code == 200 and r.headers["content-type"] == "font/woff2" and len(r.content) < 50_000
    assert (LOOK.parent / "OFL.txt").exists()


# ---- The look both pages share, and the parcel slip
def test_both_pages_take_their_colours_from_one_file():
    named = set(re.findall(r"(--[a-z0-9-]+):", LOOK.read_text()))
    pages = [WEB / "chat.html", *(SRC / "console" / "web" / n for n in ("app.html", "login.html"))]
    assert all('href="/look.css"' in p.read_text() for p in pages)
    for css in (WEB / "chat.css", SRC / "console" / "web" / "app.css"):
        text = css.read_text()
        assert not re.search(r"--[a-z0-9-]+:", text), "a colour of its own"
        assert set(re.findall(r"var\((--[a-z0-9-]+)\)", text)) <= named


def parcel(web, c) -> dict:
    return web.get(f"/api/chat/{c.row['public_token']}/messages").json()["parcel"]


def test_the_slip_says_which_parcel_and_how_it_stands(web, chat):
    c = chat()
    first = parcel(web, c)
    assert first["last4"] == c.row["awb"][-4:] and c.row["awb"] not in str(first)
    assert first["due"].startswith("₹") and first["state"]["colour"] == "amber"
    c.say("1")
    assert parcel(web, c)["state"]["colour"] == "amber"  # picked, but nobody has said yes
    c.say("Yes, correct")
    assert parcel(web, c)["state"]["colour"] == "green" and "booked" in parcel(web, c)["state"]["text"]
    assert [s["kind"] for s in parcel(web, c)["state"]["steps"]] == ["was", "next", ""]  # never "delivered": nobody tells us


def test_the_slip_when_a_person_has_the_chat_and_after_a_stop(web, chat):
    c = chat()
    c.take()
    state = parcel(web, c)["state"]
    assert state["colour"] == "blue" and state["headline"] == "Our team will reply to you here"
    c = chat()
    c.say("STOP")
    assert c.row["suppressed"] and parcel(web, c)["state"] is None


def test_the_slip_for_a_return_asks_for_no_money(web, ctx, chat):
    c = chat()
    with ctx.db.tx() as conn:
        conversations.update(conn, c.cid, phase="RETURNING")
    r = parcel(web, c)
    assert r["due"] is None and r["state"]["headline"] == "Your return is recorded"
    assert r["state"]["colour"] == "green" and "steps" not in r["state"]


def test_the_slip_promises_no_answer_that_nobody_promised(web, ctx, chat):
    c = chat()
    for reason, colour in (("no_reply", "amber"), ("stop_check", "amber"), ("asked_human", "blue")):
        with ctx.db.tx() as conn:
            conversations.update(conn, c.cid, phase="NEEDS_DESK", desk_reason=reason)
        assert parcel(web, c)["state"]["colour"] == colour


def test_choices_are_buttons_so_the_text_does_not_list_them_again(web, ctx, chat):
    c = chat()
    shown = web.get(f"/api/chat/{c.row['public_token']}/messages").json()["messages"][0]
    sent = c.sent()[0]["body"]  # what was sent stays as it was
    assert "1. " in sent and "Reply with a number." in sent
    assert "1. " not in shown["text"] and "Reply with a number." not in shown["text"]
    assert shown["text"] == "Which delivery time suits you?" and len(shown["options"]) == 3


def test_only_the_choices_themselves_are_left_out():
    address = "Please check:\n5. Cross Street\nReply Yes or No."
    yes_no = [{"label": "Yes", "send": "Yes, correct"}, {"label": "No", "send": "No"}]
    assert slip.without_list(address, yes_no) == "Please check:\n5. Cross Street"
    assert slip.without_list(address, None) == address
    two = [{"label": "Friday / शुक्रवार", "send": "1"}]
    assert slip.without_list("When?\n1. Friday\n\nकब?\n1. शुक्रवार", two) == "When?\n\nकब?"


@pytest.mark.parametrize("language", list(templates.FILES))
def test_the_amount_on_the_slip_reads_well_in_every_language(web, ctx, chat, language):
    c = chat()
    with ctx.db.tx() as conn:
        conversations.update(conn, c.cid, language=language)
    r = parcel(web, c)
    assert (
        r["due"][0] == "₹"
        and "{" not in r["goods"] + r["due"]
        and "  " not in str(r)
        and r["number"]
        and r["state"]["text"]
    )


def test_a_wrong_link_gets_a_page_and_not_code(web, chat):
    r = web.get("/c/" + "x" * 32)
    assert r.status_code == 404 and "text/html" in r.headers["content-type"] and "<h1" in r.text
    token = chat().row["public_token"]
    mail = web.get(f"/c/{token}.", follow_redirects=False)  # a mail program takes the full stop into the link
    assert mail.is_redirect and mail.headers["location"].endswith(token)


def test_the_page_says_when_the_chat_is_closed(web, chat):
    c = chat()
    url = f"/api/chat/{c.row['public_token']}/messages"
    assert web.get(url).json()["closed"] is False
    web.post(url, json={"text": "stop", "client_id": "a"})
    assert web.get(url).json()["closed"] is True


def test_a_number_means_the_list_that_was_on_the_screen(web, ctx, chat):
    """The bot sent a new list while the customer pressed a number of the old one."""
    c = chat()
    url = f"/api/chat/{c.row['public_token']}/messages"
    old = web.get(url).json()["messages"][-1]["seq"]
    web.post(url, json={"text": "2", "client_id": "a", "seen": old})
    web.post(url, json={"text": "1", "client_id": "b", "seen": old})
    assert ctx.courier.writes == []
