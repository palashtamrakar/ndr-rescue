"""The shared base with all four parts fake: start the web service, chat, book, and see the rows."""

from fastapi.testclient import TestClient

from core import proposals
from core.app import create_app
from core.types import DESK_REASONS, PHASES, WriteResult
from fakes.seed import STATES, seed


def test_web_service_starts(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)  # the test run still needs it
    with TestClient(create_app(ctx)) as web:
        health = web.get("/healthz")
        assert health.status_code == 200 and health.json() == {"ok": True, "jobs": "off", "fakes": health.json()["fakes"]}
        assert "not built" in web.get("/ops").text and web.get("/nothing").status_code == 404


def test_book_with_a_yes_then_nothing_more_to_confirm(ctx, make_chat):
    cid, now = make_chat(ctx), ctx.clock.now()
    assert ctx.chat.start(cid).messages and ctx.chat.start(cid).messages == []
    with ctx.db.tx() as conn:
        p = proposals.create(
            conn, cid, "reattempt", {"date": "2026-12-24", "slot": "evening"}, "customer", now
        )
    assert ctx.courier.commit(p["id"], "message:2", 0, 0).state == "succeeded"
    assert ctx.courier.commit(p["id"], "message:3", 0, 0).code == "not_current"
    assert len(ctx.courier.writes) == 1
    with ctx.db.tx() as conn:
        c = conn.execute("SELECT * FROM conversation WHERE id = %s", (cid,)).fetchone()
    assert (c["phase"], c["outcome"], c["resolved_at"]) == ("BOOKED", "booked", now)


def test_fake_courier_can_fail(ctx, make_chat):
    now = ctx.clock.now()

    def book(result, date="2026-12-24"):
        cid = make_chat(ctx)
        ctx.courier.next_results = [result] if result else []
        with ctx.db.tx() as conn:
            p = proposals.create(conn, cid, "reattempt", {"date": date, "slot": "evening"}, "customer", now)
        got = ctx.courier.commit(p["id"], "message:1", 0, 0)
        with ctx.db.tx() as conn:
            return got, conn.execute("SELECT * FROM conversation WHERE id = %s", (cid,)).fetchone()

    got, conv = book(None, date="2026-12-27")
    assert (got.state, got.code, conv["phase"]) == ("refused", "too_late", "NEW")
    got, conv = book(WriteResult("unknown"))
    assert conv["phase"] == "WRITING" and conv["resolved_at"] is None
    ctx.courier.settle(got.write_id)
    assert ctx.chat.settled[0][1].state == "succeeded"
    assert book(WriteResult("rejected", "BAD_DATE"))[1]["desk_reason"] == "write_rejected"
    assert book(WriteResult("unknown", "mismatch"))[1]["desk_reason"] == "write_unknown"


def test_seed_covers_every_state(ctx):
    ids = seed(ctx, copies=1)
    with ctx.db.tx() as conn:
        rows = conn.execute(
            "SELECT phase, desk_reason, owner, stop_requested_at FROM conversation"
        ).fetchall()
        kinds = {r["kind"] for r in conn.execute("SELECT DISTINCT kind FROM event").fetchall()}
    assert len(ids) == len(rows) == len(STATES)
    assert {r["phase"] for r in rows} == set(PHASES)
    assert {r["desk_reason"] for r in rows if r["desk_reason"]} == set(DESK_REASONS) - {"action_not_allowed"}
    assert (
        sum(r["owner"] != "bot" for r in rows) == 3
        and sum(r["stop_requested_at"] is not None for r in rows) == 1
    )
    assert {"write_result", "opted_out", "taken_over", "stop_requested", "read_back"} <= kinds
    assert seed(ctx, copies=1) == ids  # running it twice adds nothing
