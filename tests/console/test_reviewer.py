"""The entry without a password, for reviewers of the demo. Off unless REVIEWER_LOGIN is true."""

import pytest
from conftest import Desk
from fastapi.testclient import TestClient

from core.app import create_app


@pytest.fixture
def demo(make_ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    app = create_app(make_ctx(real=("console",), reviewer_login=True))
    with TestClient(app):
        yield app


def me(web):
    return web.get("/ops/api/conversations").json()["me"]


def test_it_is_off_by_default(app, desk):
    web = Desk(app, "", "").web
    assert "Skip login" not in web.get("/ops").text and "<!--reviewer-->" not in web.get("/ops").text
    assert web.post("/ops/persona", data={"persona": "manager"}).status_code == 404
    assert web.get("/ops/api/conversations").status_code == 401
    assert me(desk.web)["reviewer"] is False


def test_the_button_stands_right_below_log_in(demo):
    page = Desk(demo, "", "").web.get("/ops").text
    login, skip, hint = (page.index(x) for x in ("Log in</button>", "Skip login", 'class="hint"'))
    assert login < skip < hint
    for name in ("Ops worker", "Manager", "Customer"):
        assert f"<strong>{name}</strong>" in page


def test_entering_and_changing_the_persona(demo):
    web = Desk(demo, "", "").web
    assert web.post("/ops/persona", data={"persona": "operator"}).headers["location"] == "/ops"
    assert (me(web)["role"], me(web)["name"], me(web)["admin"]) == ("operator", "Reviewer.ops", False)
    assert web.get("/ops/api/overrides").status_code == 403
    old = web.cookies["ops_session"]
    web.post("/ops/persona", data={"persona": "manager"})
    assert me(web)["role"] == "manager" and web.get("/ops/api/overrides").status_code == 200
    stranger = Desk(demo, "", "").web
    assert stranger.get("/ops/api/conversations", headers={"cookie": f"ops_session={old}"}).status_code == 401


@pytest.mark.parametrize("persona", ["", "admin", "customer"])
def test_only_the_known_personas(demo, persona):
    answer = Desk(demo, "", "").web.post("/ops/persona", data={"persona": persona})
    assert answer.status_code == 422 and "set-cookie" not in answer.headers


def test_another_site_cannot_change_the_persona(demo):
    answer = Desk(demo, "", "").web.post(
        "/ops/persona", data={"persona": "manager"}, headers={"sec-fetch-site": "cross-site"}
    )
    assert answer.status_code == 403 and "set-cookie" not in answer.headers


def test_the_passwords_still_work(demo):
    assert me(Desk(demo, "Fatima", "test-password").web)["name"] == "Fatima"


def test_the_example_is_invented_and_fits_the_pages(demo, desk):
    web = Desk(demo, "", "").web
    found = web.get("/ops/static/example.json").json()
    assert found["numbers"].keys() == desk.web.get("/ops/api/metrics").json().keys()
    assert found["check"].keys() == desk.web.get("/ops/api/readings").json().keys()
    assert found["check"]["readings"] and all(r["awb"].startswith("EXAMPLE") for r in found["check"]["readings"])
    script = web.get("/ops/static/app.js").text
    assert "Example, not real results." in script
