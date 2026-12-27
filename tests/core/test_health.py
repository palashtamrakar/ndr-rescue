"""/healthz must answer also when every thread and every database connection of the app is taken."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from core import app as core_app
from core.db import Database


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    app = core_app.create_app(ctx)
    app.state.go = threading.Event()
    app.state.busy = threading.Semaphore(0)

    def wait() -> None:
        app.state.busy.release()
        app.state.go.wait(10)

    app.add_api_route("/wait", wait)
    with TestClient(app) as client:
        yield client
        app.state.go.set()


def test_it_needs_no_shared_thread(web, monkeypatch):
    crowd = [threading.Thread(target=web.get, args=("/wait",)) for _ in range(core_app.WEB_THREADS)]
    [t.start() for t in crowd], [web.app.state.busy.acquire(timeout=10) for _ in crowd]
    began = time.monotonic()
    r = web.get("/healthz")
    assert r.status_code == 200 and r.json()["ok"] and time.monotonic() - began < 1
    web.app.state.go.set(), [t.join() for t in crowd]


def test_it_needs_no_connection_of_the_app(web, ctx):
    held = [ctx.db.pool.getconn() for _ in range(ctx.db.pool.max_size)]
    try:
        assert web.get("/healthz").status_code == 200
    finally:
        [ctx.db.pool.putconn(c) for c in held]


def test_it_says_so_when_the_database_is_gone(web, ctx, monkeypatch):
    monkeypatch.setattr(ctx, "db", Database("postgresql://nobody@127.0.0.1:1/nothing"))
    r = web.get("/healthz")
    assert r.status_code == 503 and r.json()["ok"] is False


def test_it_tells_strangers_no_version(web, ctx):
    assert web.get("/healthz").json() == {"ok": True, "jobs": "off", "fakes": sorted(ctx.settings.fakes)}


def test_late_work_shows(make_ctx, database, clock, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    monkeypatch.setattr(core_app.Runner, "run_one", lambda self, only=None: False)
    with TestClient(core_app.create_app(make_ctx(jobs_enabled=True))) as client:
        assert client.get("/healthz").json()["jobs"] == "ok"
        monkeypatch.setattr(core_app.Runner, "run_one", lambda self, only=None: 1 / 0)  # every round fails
        time.sleep(0.1)
        clock.advance(minutes=6)
        assert client.get("/healthz").json()["jobs"] == "late"


def test_headers(web):
    r = web.get("/api/nothing", headers={"x-forwarded-proto": "https"})
    assert r.headers["cache-control"] == "no-store" and "max-age" in r.headers["strict-transport-security"]
    assert "strict-transport-security" not in web.get("/healthz").headers
    assert web.get("/healthz", headers={"x-long": "x" * 40_000}).status_code == 431
