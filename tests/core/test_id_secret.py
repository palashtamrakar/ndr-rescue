"""ID_SECRET makes the hashes that remember who said STOP. It never changes, so APP_SECRET may."""

import pytest
from fastapi.testclient import TestClient

from core import conversations, settings
from core.app import create_app
from core.secrets import Secrets, ensure_tenant, tenant_key

PHONE = "0000077777"


@pytest.fixture
def start(make_ctx, database, monkeypatch):
    """start(app_secret="b", id_secret="a") starts the app on this database. Returns its context."""
    monkeypatch.setattr(database, "close", lambda: None)

    def run(**kw):
        ctx = make_ctx(**kw)
        with TestClient(create_app(ctx)):
            return ctx

    return run


def stop(ctx, make_chat):
    with ctx.db.tx() as conn:
        conversations.suppress(conn, make_chat(ctx, phone=PHONE), "customer", ctx.clock.now())


def is_stopped(ctx, make_chat) -> bool:
    cid = make_chat(ctx, phone=PHONE)
    with ctx.db.tx() as conn:
        return conversations.get(conn, cid)["suppressed"]


def test_without_it_nothing_changes():
    old, new = Secrets("a"), Secrets("a", "a")
    assert old.phone_hash(PHONE) == new.phone_hash(PHONE) == old.digest("phone", PHONE)
    assert old.tenant_ref("key") == new.tenant_ref("key") == old.digest("tenant", "key")[:16]


def test_a_new_app_secret_keeps_every_stop(start, make_chat):
    stop(start(app_secret="old"), make_chat)
    ctx = start(app_secret="new", id_secret="old")
    assert is_stopped(ctx, make_chat)
    with ctx.db.tx() as conn:  # and our own courier key can be read again
        ref = ctx.box.tenant_ref(ctx.settings.tms_api_key)
        assert tenant_key(conn, ctx.box, ref) == ctx.settings.tms_api_key


@pytest.mark.parametrize("wrong", [dict(app_secret="new"), dict(app_secret="old", id_secret="new")])
def test_the_app_does_not_start_if_it_would_forget_the_stops(start, make_chat, wrong):
    stop(start(app_secret="old"), make_chat)
    with pytest.raises(RuntimeError, match="ID_SECRET"):
        start(**wrong)
    assert is_stopped(start(app_secret="old"), make_chat)  # nothing was changed by the refused start


@pytest.mark.parametrize("wrong", [dict(app_secret="new"), dict(app_secret="old", id_secret="new")])
def test_a_database_from_before_this_check(make_ctx, start, make_chat, wrong):
    """It has no fingerprint yet. The saved keys show which secret made the hashes."""
    ctx = make_ctx(app_secret="old")
    with ctx.db.tx() as conn:
        ensure_tenant(conn, ctx.box, ctx.settings.tms_api_key, "live")
    stop(ctx, make_chat)
    with pytest.raises(RuntimeError, match="ID_SECRET"):
        start(**wrong)
    assert is_stopped(start(app_secret="new", id_secret="old"), make_chat)


def test_the_setting():
    env = {k: "x" for k in settings.REQUIRED}
    assert settings.load(env).id_secret is None
    loaded = settings.load({**env, "ID_SECRET": "long random text"})
    assert loaded.id_secret == "long random text" and "long random text" not in repr(loaded)
