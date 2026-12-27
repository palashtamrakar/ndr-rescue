"""An admin blocks and allows addresses. A blocked person is out at once, also with a page still open."""

import pytest
from conftest import Desk

from console import auth, routes
from core import calls


@pytest.fixture
def ctx(make_ctx):
    return make_ctx(real=("console",), admin_email="asha@dellivery.com")


@pytest.fixture
def admin(app):
    return Desk(app, "Asha", "test-manager")


def set_(who, name: str, **what):
    return who.post("/people", {"email": f"{name}@dellivery.com", **what})


def login(app, name, password="test-password"):
    return Desk(app, "", "").web.post("/ops/login", data={"email": f"{name}@dellivery.com", "password": password})


def test_a_blocked_person_loses_an_open_session_at_once(app, admin, desk):
    assert desk.get("/conversations").status_code == 200
    assert set_(admin, "FATIMA", blocked=True).status_code == 200  # big and small letters are the same
    assert desk.get("/conversations").status_code == 401 and "Log in" in desk.web.get("/ops").text
    no = login(app, "Fatima")
    assert no.status_code == 403 and "blocked" in no.text and "set-cookie" not in no.headers
    assert login(app, "fatima", "guess").status_code == 401  # a wrong password tells nothing about the address
    set_(admin, "fatima", blocked=False)
    assert login(app, "fatima").status_code == 303


def test_an_address_can_be_blocked_before_its_first_login(app, admin):
    set_(admin, "former.colleague", blocked=True)
    assert login(app, "former.colleague").status_code == 403


def test_admin_work_needs_the_address_and_the_manager_password(app, admin, desk, boss):
    half = Desk(app, "Asha", "test-password")  # the right address, with the desk password
    for who in (desk, boss, half):
        assert who.get("/people").status_code == 403 and set_(who, "ravi", blocked=True).status_code == 403
        assert who.get("/conversations").json()["me"]["admin"] is False
    assert admin.get("/conversations").json()["me"]["admin"] is True


def test_an_admin_can_make_another_one(app, admin, boss):
    set_(admin, "ritu", admin=True)
    assert set_(boss, "ravi", blocked=True).status_code == 200
    set_(admin, "ritu", admin=False)
    assert boss.get("/people").status_code == 403


def test_the_first_admin_can_never_be_locked_out(admin, boss):
    set_(admin, "ritu", admin=True)
    assert set_(boss, "asha", blocked=True).status_code == 409
    assert set_(admin, "asha", admin=False).status_code == 409  # nor lock themselves out
    assert set_(admin, "x@dellivery.com.evil", blocked=True).status_code == 422


def test_the_chats_of_a_blocked_person_are_free(admin, desk, other, ctx, make_chat, world):
    cid, on_a_call = make_chat(ctx), make_chat(ctx)
    desk.take(cid), desk.take(on_a_call)
    with ctx.db.tx() as conn:
        calls.ring(conn, on_a_call, "offer", ctx.clock.now())
    set_(admin, "fatima", blocked=True)
    for chat in (cid, on_a_call):
        assert (world.conv(chat)["owner"], world.conv(chat)["phase"]) == ("bot", "NEEDS_DESK")
        other.take(chat)


def test_every_change_is_kept(admin, desk, world):
    set_(admin, "fatima", blocked=True), set_(admin, "fatima", blocked=True)
    (row,) = world.sql("SELECT actor, detail FROM event WHERE kind = 'person_blocked'")
    assert row["actor"] == "human:Asha" and row["detail"] == {"who": "Fatima", "on": True}
    (fatima,) = [p for p in admin.get("/people").json()["people"] if p["name"] == "Fatima"]
    assert fatima["blocked"] and fatima["changed_by"] == "Asha" and fatima["last_login_at"]


def test_two_addresses_are_never_the_same_person():
    names = {auth.name_of(f"{x}@dellivery.com") for x in ("ravi", "ravi.k", "ravi-k", "ravik", "ravi_k")}
    assert len(names) == 5


def test_a_wrong_first_admin_stops_the_start(make_ctx):
    with pytest.raises(SystemExit, match="ADMIN_EMAIL"):
        routes.router(make_ctx(real=("console",), admin_email="asha@example.com"))
