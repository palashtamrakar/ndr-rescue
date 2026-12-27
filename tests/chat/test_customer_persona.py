"""The customer persona for reviewers of the demo."""

import pytest
from fastapi.testclient import TestClient

from core import conversations
from core.app import create_app
from core.secrets import ensure_tenant
from core.types import CourierDown, Ndr


@pytest.fixture
def demo(make_ctx):
    return make_ctx(real=("chat",), reviewer_login=True)


@pytest.fixture
def web(demo, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(demo), follow_redirects=False) as client:
        yield client


@pytest.fixture
def parcels(demo, clock, web):
    """Two real chats of our own key, as the poller makes them."""
    for n in (1, 2):
        ndr = Ndr(f"NDR{n}", f"AWB{n}", "CUSTOMER_NOT_REACHABLE", clock.now(), brand="Plum", cod_amount=300, item_name="Kurta",
                  phone=f"000000000{n}", preferred_language="en")  # fmt: skip
        demo.courier.add(ndr)
        with demo.db.tx() as conn:
            ref = ensure_tenant(conn, demo.box, demo.settings.tms_api_key, "live")
            conversations.create_for_ndr(conn, demo.box, ndr, ref, "live", "poll", clock.now(), contact=False)


def chats(ctx, mode="eval"):
    with ctx.db.tx() as conn:
        return conn.execute("SELECT * FROM conversation WHERE mode = %s ORDER BY created_at", (mode,)).fetchall()


def go(web, address="/reviewer/customer", **kw):
    return web.post(address, **kw)


def test_off_by_default(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        assert go(client).status_code == 404


def test_one_click_opens_a_test_chat_that_works(web, demo, parcels):
    answer = go(web)
    assert answer.status_code == 303
    (chat,) = chats(demo)
    assert answer.headers["location"] == f"/c/{chat['public_token']}"
    page = web.get(answer.headers["location"])
    assert page.status_code == 200 and "form-action 'self'" in page.headers["content-security-policy"]
    home = f"/api/chat/{chat['public_token']}/messages"
    first = web.get(home).json()
    assert first["reviewer"] is True and first["messages"] and first["parcel"]["goods"] == "Plum Kurta"
    assert web.post(home, json={"text": "tomorrow evening"}).status_code == 200
    assert web.post(home, json={"text": "yes, correct"}).status_code == 200
    assert [w[:2] for w in demo.courier.writes] == [(chat["awb"], "reattempt")]


def test_coming_back_keeps_the_chat_and_another_customer_is_new(web, demo, parcels):
    first = go(web).headers["location"]
    token = first.removeprefix("/c/")
    web.post(f"/api/chat/{token}/messages", json={"text": "hello"})
    assert go(web).headers["location"] == first
    assert go(web, "/reviewer/customer?new=true").headers["location"] != first
    assert len({c["awb"] for c in chats(demo)}) == 2  # the parcel that nobody has tried comes first


def test_a_real_customers_page_has_no_personas(web, demo, parcels):
    token = chats(demo, "live")[0]["public_token"]
    assert web.get(f"/api/chat/{token}/messages").json()["reviewer"] is False
    web.cookies.set("reviewer_chat", token, path="/reviewer")
    assert go(web).headers["location"] != f"/c/{token}"


def test_a_kind_page_when_there_is_no_parcel(web, demo):
    assert go(web).status_code == 503 and "No test chat right now" in go(web).text


def test_a_courier_that_is_down(web, demo, parcels, monkeypatch):
    def down(*args, **kw):
        raise CourierDown("x")

    monkeypatch.setattr(demo.courier, "get_ndr", down)
    assert go(web).status_code == 503 and not chats(demo)


def test_not_too_many_at_once(web, demo, parcels):
    for _ in range(6):
        token = go(web, "/reviewer/customer?new=true").headers["location"].removeprefix("/c/")
        web.post(f"/api/chat/{token}/messages", json={"text": "hello"})
    assert go(web, "/reviewer/customer?new=true").status_code == 503


def test_another_site_cannot_open_one(web, demo, parcels):
    assert go(web, headers={"sec-fetch-site": "cross-site"}).status_code == 403 and not chats(demo)
