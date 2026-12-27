import re
from uuid import uuid4

import pytest
from conftest import Desk

from console import auth

SECTION_12 = {
    ("get", "/ops/api/conversations"),
    ("get", "/ops/api/conversations/{conversation_id}"),
    ("get", "/ops/api/conversations/{conversation_id}/timeline"),
    ("post", "/ops/api/conversations/{conversation_id}/takeover"),
    ("post", "/ops/api/conversations/{conversation_id}/handback"),
    ("post", "/ops/api/conversations/{conversation_id}/messages"),
    ("post", "/ops/api/conversations/{conversation_id}/actions"),
    ("post", "/ops/api/conversations/{conversation_id}/opt-out"),
    ("post", "/ops/api/conversations/{conversation_id}/stop-override"),
    ("post", "/ops/api/conversations/{conversation_id}/close"),
    ("post", "/ops/api/conversations/{conversation_id}/flag"),
    ("get", "/ops/api/metrics"),
    ("get", "/ops/api/overrides"),
    ("post", "/ops/api/overrides/{override_id}/seen"),
    ("post", "/ops/api/readings/{message_id}/label"),
}


def api_routes(app):
    return {
        (method, path)
        for path, methods in app.openapi()["paths"].items()
        if path.startswith("/ops/api")
        for method in methods
    }


def test_no_api_route_works_without_a_login(app):
    routes = api_routes(app)
    assert SECTION_12 <= routes
    stranger = Desk(app, "", "")
    for method, path in routes:
        url = re.sub(r"\{\w+\}", str(uuid4()), path)
        body = {"epoch": 0, "text": "x", "op": "rto", "act": "confirm"} if method == "post" else None
        response = stranger.web.request(method, url, json=body)
        assert response.status_code == 401, f"{method} {path} answered {response.status_code}"


def test_the_report_has_no_way_to_delete_or_edit(app):
    methods = {(m, p) for m, p in api_routes(app) if "overrides" in p}
    assert methods == {("get", "/ops/api/overrides"), ("post", "/ops/api/overrides/{override_id}/seen")}


def test_the_login_cookie(app):
    web = Desk(app, "", "").web
    assert "Log in" in web.get("/ops").text
    wrong = web.post("/ops/login", data={"email": "fatima@dellivery.com", "password": "nope"})
    assert wrong.status_code == 401 and "set-cookie" not in wrong.headers

    right = web.post("/ops/login", data={"email": " Fatima@Dellivery.COM ", "password": "test-password"})
    cookie = right.headers["set-cookie"].lower()
    assert right.status_code == 303 and right.headers["location"] == "/ops"
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=43200" in cookie
    assert "secure" not in cookie  # localhost has no https
    assert 'data-view="chats"' in web.get("/ops").text
    assert web.get("/ops/api/conversations").json()["me"]["name"] == "Fatima"

    away = Desk(app, "", "", base_url="https://desk.example")
    public = away.web.post("/ops/login", data={"email": "fatima@dellivery.com", "password": "test-password"})
    assert "secure" in public.headers["set-cookie"].lower()


def test_the_manager_password_adds_the_manager_role(boss, desk):
    assert boss.get("/conversations").json()["me"]["role"] == "manager"
    assert boss.get("/overrides").status_code == 200
    assert desk.get("/overrides").status_code == 403


def test_equal_passwords_never_make_a_manager(make_ctx):
    ctx = make_ctx(real=("console",), manager_password="same", ops_password="same")
    assert auth.check_password(ctx, "same") == "operator"


def test_a_session_ends_after_12_hours_and_cannot_be_edited(ctx, desk, clock):
    token = desk.web.cookies["ops_session"]
    body, signature = token.split(".")
    assert auth.read(ctx, token).role == "operator"
    promoted = auth.sign(ctx, auth.Session("fatima@dellivery.com", "manager")).split(".")[0]
    for forged in (f"{promoted}.{signature}", f"{body}.{'0' * 64}", "junk", "", "é.é"):
        assert auth.read(ctx, forged) is None
    clock.advance(hours=11, minutes=59)
    assert desk.get("/conversations").status_code == 200
    clock.advance(minutes=2)
    assert desk.get("/conversations").status_code == 401


def test_changing_the_password_logs_people_out(ctx, make_ctx, desk):
    token = desk.web.cookies["ops_session"]
    assert auth.read(make_ctx(real=("console",), ops_password="new-one"), token) is None


def test_logging_out(desk):
    desk.web.post("/ops/logout")
    assert desk.get("/conversations").status_code == 401


def test_wrong_passwords_are_slowed_down(app, clock):
    web = Desk(app, "", "").web
    post = lambda password: web.post("/ops/login", data={"email": "fatima@dellivery.com", "password": password})
    assert [post("guess").status_code for _ in range(5)] == [401] * 5
    held = post("test-password")  # even the right one waits, or the pause would slow nobody
    assert held.status_code == 429 and held.headers["retry-after"] == "2"
    clock.advance(seconds=2)
    assert post("guess").status_code == 401
    assert post("guess").headers["retry-after"] == "4"  # the pause doubles
    clock.advance(seconds=4)
    assert post("test-password").status_code == 303
    assert post("guess").status_code == 401  # a right password cleared the count


def test_one_person_does_not_lock_out_the_office(app, clock):
    """Everybody in an office comes from the same address."""
    web = Desk(app, "", "").web
    post = lambda name, password: (
        web.post("/ops/login", data={"email": f"{name}@dellivery.com", "password": password}).status_code
    )
    seen = []
    for _ in range(14 * 60):  # one person keeps trying, once a second
        seen.append(post("Ravi", "guess"))
        clock.advance(seconds=1)
    assert seen.count(401) > 5 and post("RAVI", "test-password") == 429  # the same address, typed another way
    assert post("Fatima", "test-password") == 303


def test_many_names_from_one_address_are_slowed_down_too(app, clock):
    web = Desk(app, "", "").web
    post = lambda name, password: (
        web.post("/ops/login", data={"email": f"{name}@dellivery.com", "password": password}).status_code
    )
    assert [post(f"guess{n}", "guess") for n in range(20)] == [401] * 20
    assert post("Another", "guess") == 429
    clock.advance(seconds=2)
    assert post("Fatima", "test-password") == 303
    assert post("Another", "guess") == 401  # the next pause is longer, also after somebody's right password
    clock.advance(seconds=2)
    assert post("Another", "guess") == 429


@pytest.mark.parametrize(
    "email",
    ["", "   ", "fatima", "@dellivery.com", "fatima@dellivery.com.evil.com", "fatima@evil.com", "fatima@delivery.com",
     "fatima@dellivery.com@evil.com", "fatima@evil.com?@dellivery.com", "a b@dellivery.com", "fatima@sub.dellivery.com",
     "fatima@xdellivery.com", "f\u0430tima@dellivery.com", "fatima@dell\u0131very.com", "fatima@\u212aellivery.com",
     "fatima@dellivery\u2024com", "fatima+2@dellivery.com", "fatima@dellivery.com\n", "<b>@dellivery.com",
     f"{'x' * 51}@dellivery.com"],
)  # fmt: skip
def test_only_an_address_at_exactly_our_domain(app, email):
    web = Desk(app, "", "").web
    no = web.post("/ops/login", data={"email": email, "password": "test-password"})
    assert no.status_code == 422 and "@dellivery.com" in no.text and "set-cookie" not in no.headers


def test_the_login_page_says_that_it_is_a_demo(app):
    page = Desk(app, "", "").web.get("/ops").text
    assert "This is a demo login." in page and "Nobody checks that the address is yours" in page


def test_a_request_from_another_site_is_refused(desk, make_chat, ctx):
    path = f"/ops/api/conversations/{make_chat(ctx)}/takeover"
    post = lambda headers: desk.web.post(path, json={"epoch": 0}, headers=headers).status_code
    # Another site, another port on this machine, and an old browser that only sends Origin.
    for site in ("cross-site", "same-site"):
        assert post({"Sec-Fetch-Site": site, "Origin": "null"}) == 403
    assert post({"Origin": "https://evil.example"}) == 403
    login = {"email": "a@dellivery.com", "password": "b"}
    assert (
        desk.web.post("/ops/login", data=login, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    )
    assert post({"Origin": "http://localhost"}) == 200


def test_our_own_pages_post_with_a_null_origin(app, make_chat, ctx):
    """What a real browser sends under `Referrer-Policy: no-referrer`."""
    web = Desk(app, "", "").web
    ours = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}
    login = web.post("/ops/login", data={"email": "fatima@dellivery.com", "password": "test-password"}, headers=ours)
    assert login.status_code == 303 and login.headers["referrer-policy"] == "no-referrer"
    path = f"/ops/api/conversations/{make_chat(ctx)}/takeover"
    assert web.post(path, json={"epoch": 0}, headers=ours).status_code == 200


def test_pages_are_locked_down(desk):
    page = desk.web.get("/ops")
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy and "unsafe" not in policy and "frame-ancestors 'none'" in policy
    for name in ("app.js", "app.css"):
        assert desk.web.get(f"/ops/static/{name}").status_code == 200
    for name in ("app.html", "login.html", "..%2Froutes.py", "routes.py"):
        assert desk.web.get(f"/ops/static/{name}").status_code == 404
