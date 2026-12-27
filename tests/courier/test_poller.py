"""Finding new failed deliveries, and the webhook that only wakes the poller."""

from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from core.app import create_app
from core.jobs import Runner
from core.secrets import ensure_tenant


def stamp(at) -> str:
    return at.isoformat().replace("+00:00", "Z")


def poll(world, **later) -> int:
    """Runs only the two poll jobs."""
    world.ctx.clock.advance(**later)
    ours = {k: v for k, v in world.ctx.job_handlers().items() if k.startswith("poll_")}
    return Runner(world.ctx.db, world.ctx.clock, ours).run_due()


def test_2000_ndrs_load_without_a_call_for_each_shipment(world, clock):
    base = world.tms.add("DLVL0000")
    rows = [
        {**base, "awb": f"DLVL{n:04}", "ndr_id": f"NDRL{n:04}", "attempt_no": 1 + n % 2,
         "attempted_at": stamp(clock.now() - timedelta(minutes=3 * n))}
        for n in range(1, 2000)
    ]  # fmt: skip
    for r in rows:
        r.pop("_open", None)
    world.tms.load(rows)
    world.courier.start()
    began = clock.now()
    while len(world.rows("conversation")) < 2000:
        poll(world, seconds=5)
        assert clock.now() - began < timedelta(minutes=5)
    assert {c["op"] for c in world.tms.calls()} == {"feed"}
    assert world.tms.busiest_minute() <= 22
    jobs = world.rows("job", kind="first_contact")
    assert len(jobs) == 2000 and {j["priority"] for j in jobs} == {2, 7}  # fresh cases first
    assert len({r["awb"] for r in world.rows("conversation")}) == 2000
    n = len(world.tms.calls())
    while not [
        j for j in world.rows("job", kind="poll_sweep") if j["run_at"] > began + timedelta(minutes=10)
    ]:
        poll(world, seconds=20)
    assert len(world.rows("ndr_event")) == 2000 and len(world.tms.calls()) - n < 120


def test_a_new_ndr_on_a_new_last_page_is_found_in_a_minute(world):
    for n in range(100):
        world.tms.add(f"DLVP{n:03}")
    world.courier.start()
    poll(world)
    assert len(world.rows("conversation")) == 100
    world.tms.add("DLVPNEW")  # the 101st: page 3 did not exist before
    before = len(world.tms.calls())
    poll(world, seconds=60)
    assert len(world.rows("conversation", awb="DLVPNEW")) == 1
    assert [c["query"]["page"] for c in world.tms.calls()[before:]] == ["2", "3"]
    world.tms.add("DLVPNEXT")
    poll(world, seconds=60)
    assert [c["query"]["page"] for c in world.tms.calls()[-2:]] == ["3", "2"]
    assert len(world.rows("conversation")) == 102


def test_the_feed_gets_shorter(world):
    for n in range(101):
        world.tms.add(f"DLVP{n:03}")
    world.courier.start()
    poll(world)
    for n in range(60):  # booked: they leave the open list, and later rows move forward
        world.tms.tenant().by_awb[f"DLVP{n:03}"]["_open"] = False
    world.tms.add("DLVPNEW")
    poll(world, seconds=60)
    assert len(world.rows("conversation", awb="DLVPNEW")) == 1


def test_a_full_sweep_finds_what_the_last_pages_do_not_show(world):
    for n in range(200):
        world.tms.add(f"DLVP{n:03}")
    world.courier.start()
    poll(world)
    row = {**world.tms.tenant().by_awb["DLVP000"], "awb": "DLVPOLD", "ndr_id": "NDROLD"}
    world.tms.add("DLVPOLD")
    ndrs = world.tms.tenant().ndrs
    ndrs.insert(3, ndrs.pop())  # on page 1
    assert row["awb"] == "DLVPOLD"
    for _ in range(9):
        poll(world, minutes=1)
    assert world.rows("conversation", awb="DLVPOLD") == []
    poll(world, minutes=1)
    assert len(world.rows("conversation", awb="DLVPOLD")) == 1


def test_only_our_own_key_is_polled(world, make_ctx):
    with world.ctx.db.tx() as conn:
        tester = ensure_tenant(conn, world.ctx.box, "tester-key", "eval")
        conn.execute("UPDATE tenant SET poll = true WHERE ref = %s", (tester,))
    assert world.courier.poller.poll_latest({"tenant_ref": tester}) is None
    assert world.courier.poller.poll_sweep({"tenant_ref": tester}) is None
    world.courier.start()
    assert {j["tenant_ref"] for j in world.rows("job")} == {
        world.ctx.box.digest("tenant", world.ctx.settings.tms_api_key)[:16]
    }
    off = make_ctx(real=("courier",))  # POLL_ENABLED=false, although it was on before
    for j in world.rows("job"):
        assert off.job_handlers()[j["kind"]](j) is None
    assert world.tms.calls() == []


def test_polling_survives_faults_and_one_bad_row(world, caplog):
    world.tms.add("DLVGOOD")
    world.tms.add("DLVBAD", attempted_at="yesterday")
    world.tms.fail("error_before", on="feed", times=8)
    world.courier.start()
    poll(world)
    assert world.rows("conversation") == []
    poll(world, seconds=60)
    assert [c["awb"] for c in world.rows("conversation")] == ["DLVGOOD"]
    assert "ALERT 1 unreadable" in caplog.text
    del world.tms.tenants[world.ctx.settings.tms_api_key]
    poll(world, seconds=60)
    assert "refused our own key" in caplog.text
    assert all(j["state"] == "waiting" for j in world.rows("job") if j["kind"].startswith("poll_"))


def test_the_webhook_only_wakes_the_poller(world, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)  # the test run still needs it
    with TestClient(create_app(world.ctx)) as web:  # starting the app also starts the poll jobs
        poll(world)
        world.tms.add("DLVHOOK")
        assert web.post("/hooks/tms/wrong", json={"awb": "DLVEVIL"}).status_code == 404
        assert web.post("/hooks/tms/ключ", content=b"x").status_code == 404
        assert poll(world, seconds=20) == 0
        for _ in range(20):
            assert web.post("/hooks/tms/test-hook", content=b"not even json").status_code == 200
        assert poll(world) == 1
        assert [c["awb"] for c in world.rows("conversation")] == ["DLVHOOK"]
        web.post("/hooks/tms/test-hook", json={})
        assert poll(world) == 0  # not again within 10 seconds
        assert poll(world, seconds=10) == 1


def test_a_known_ndr_is_not_changed_by_the_feed(world):
    world.tms.add("DLVK1")
    world.courier.start()
    poll(world)
    cid = world.row("conversation")["id"]
    world.book(cid)
    world.tms.tenant().by_awb["DLVK1"]["_open"] = True
    poll(world, minutes=11)
    assert world.row("conversation")["phase"] == "BOOKED" and len(world.rows("ndr_event")) == 1


def test_the_last_look_that_worked_is_saved(world, clock):
    world.tms.add("DLVPOLL")
    world.courier.start()
    began = clock.now()
    seen = lambda: world.row("note", name="last_poll")["at"]
    assert seen() == began  # it counts from the start, so a first look that never works shows up too
    poll(world, seconds=5)
    assert seen() == began + timedelta(seconds=5)
    world.tms.fail("error_before", on="any", times=None)
    poll(world, minutes=2)
    assert seen() == began + timedelta(seconds=5)


def test_a_key_that_was_first_used_by_a_tester_can_become_ours(world):
    key, box = world.ctx.settings.tms_api_key, world.ctx.box
    with world.ctx.db.tx() as conn:
        ensure_tenant(conn, box, key, "eval")
    world.tms.add("DLVPMODE")
    world.courier.start()
    poll(world)
    assert len(world.rows("conversation", awb="DLVPMODE")) == 1
    with world.ctx.db.tx() as conn:
        ensure_tenant(conn, box, key, "eval")  # a tester uses it again: it stays ours
    assert world.row("tenant")["mode"] == "live"


def test_the_app_does_not_start_if_it_could_not_poll(world, monkeypatch):
    with world.ctx.db.tx() as conn:
        ref = ensure_tenant(conn, world.ctx.box, "another key", "eval")
    monkeypatch.setattr("courier.poller.ensure_tenant", lambda *args, **kw: ref)
    with pytest.raises(RuntimeError, match="POLL_ENABLED"):
        world.courier.start()


def test_a_new_key_of_ours_does_not_start_the_same_chats_again(world, caplog):
    world.tms.add("DLVPKEY")
    world.courier.start()
    poll(world)
    assert "TMS_API_KEY" not in caplog.text
    world.tms.add("DLVPKEY", key="our-new-key")  # the same open failed delivery, seen with the new key
    world.ctx.settings = replace(world.ctx.settings, tms_api_key="our-new-key")
    world.courier.start()
    assert (
        "TMS_API_KEY is new for this database" in caplog.text
    )  # or a new sandbox key would seem to do nothing
    world.tms.log.clear()
    poll(world, seconds=5)
    assert len(world.rows("conversation", awb="DLVPKEY")) == 1
    for key in ("test-tms-key", "our-new-key"):
        world.tms.add("DLVPNEXT", key=key)
    poll(world, minutes=11)
    (new,) = world.rows("conversation", awb="DLVPNEXT")
    assert new["tenant_ref"] == world.ctx.box.tenant_ref("our-new-key")
    assert {c["key"] for c in world.tms.log} == {"our-new-key"}  # the old one may be switched off any time
