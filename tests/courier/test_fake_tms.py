"""The fake TMS must have the real one's traps, or the other tests prove nothing. See docs/tms-replies.md."""

import json
import threading

import httpx
import pytest

from tools.fake_tms import FakeTms
from tools.fake_tms.server import Server

BOOK = {"date": "2026-12-24", "slot": "evening"}


@pytest.fixture
def tms(clock):
    t = FakeTms(now=clock.now, sleep=clock.sleep)
    t.add("DLVX1")
    return t


@pytest.fixture
def web(tms):
    headers = {"Authorization": "Bearer test-tms-key"}
    return httpx.Client(transport=tms.transport(), base_url="http://tms.invalid", headers=headers)


def write(web, op, body=None, key=None, awb="DLVX1"):
    return web.post(
        f"/v1/shipments/{awb}/{op}", json=body or {}, headers={"Idempotency-Key": key} if key else {}
    )


def test_no_key_means_a_second_booking(tms, web):
    write(web, "reattempt", BOOK), write(web, "reattempt", BOOK)
    assert len(tms.bookings("DLVX1")) == 2


def test_the_same_key_returns_the_first_result_whatever_the_body(tms, web):
    first = write(web, "reattempt", BOOK, "k1").json()
    assert first == {"awb": "DLVX1", "status": "REATTEMPT_SCHEDULED", "next_attempt": BOOK, "payment_mode": "COD",
                     "address": {"line1": "1 Old Lane", "city": "Pune", "pincode": "411001"}, "payment_link": None,
                     "opted_out": False}  # fmt: skip
    again = write(web, "reattempt", {**BOOK, "slot": "morning"}, "k1")
    other = write(web, "rto", {"reason": "customer_refused"}, "k1")
    assert again.status_code == other.status_code == 200 and again.json() == other.json() == first
    assert tms.bookings("DLVX1") == ["2026-12-24 evening"]


def test_codes(tms, web, clock):
    code = lambda r: (r.status_code, r.json()["error"]["code"])
    assert code(write(web, "reattempt", {**BOOK, "date": "2026-12-27"})) == (422, "BAD_DATE")
    clock.advance(days=1)
    assert code(write(web, "reattempt", {**BOOK, "date": "2026-12-27"})) == (422, "SUNDAY")
    assert code(write(web, "reattempt", {**BOOK, "slot": "night"})) == (422, "BAD_SLOT")
    where = {"line1": "2 New Lane", "landmark": "tank"}
    assert code(write(web, "address", {**where, "pincode": "12345"})) == (422, "BAD_PINCODE")
    assert code(write(web, "address", {**where, "pincode": "999999"})) == (422, "NOT_SERVICEABLE")
    assert code(web.get("/v1/shipments/NOPE")) == (404, "NOT_FOUND")
    assert code(web.get("/v1/ndr", headers={"Authorization": "Bearer no"})) == (401, "UNAUTHORIZED")
    assert write(web, "opt-out").json()["opted_out"] is True
    assert code(write(web, "reattempt", BOOK)) == (409, "OPTED_OUT")
    assert web.get("/v1/ndr?status=open").json()["total"] == 1  # still in the feed, with no sign of it


def test_what_it_wrongly_accepts(tms, web):
    assert write(web, "address", {"line1": "2 New Lane", "pincode": "560001"}).json()["address"] == {
        "line1": "2 New Lane", "city": "Pune", "pincode": "560001"}  # fmt: skip
    assert write(web, "rto", {"reason": "not_ordered"}).status_code == 200
    assert write(web, "reattempt", {"date": "2026-12-23", "slot": "morning"}).status_code == 200


def test_feed_pages_and_closed_ndrs(tms, web):
    for n in range(120):
        tms.add(f"DLVP{n}")
    page = web.get("/v1/ndr?status=open&page=3&per_page=500").json()
    assert (page["per_page"], page["total"], page["next_page"], len(page["data"])) == (50, 121, None, 21)
    assert page["data"][-1]["awb"] == "DLVP119" and "status" not in page["data"][0]
    write(web, "reattempt", BOOK)
    assert web.get("/v1/ndr?status=open").json()["total"] == 120
    one = web.get("/v1/ndr?awb=DLVX1").json()["data"][0]
    assert one["status"] == "closed" and one["payment_mode"] == "COD"
    assert web.get("/v1/ndr?awb=NOPE").json()["data"] == []


def test_rate_limit(tms, web, clock):
    codes = []
    for _ in range(31):
        codes.append(web.get("/v1/ndr?awb=DLVX1"))
        clock.advance(seconds=1)
    assert [r.status_code for r in codes] == [200] * 30 + [429]
    assert codes[-1].headers["Retry-After"] == "30"
    assert tms.busiest_minute() == 31


def test_server(clock):
    server = Server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", timeout=5) as web:
            row = {k: v for k, v in FakeTms().add("DLVS1").items() if k != "_open"}
            server.tms.starting_ndrs = [row]
            web.post("/_fake/clock", json={"at": "2026-12-23T10:00:00+05:30"}).raise_for_status()
            made = web.post("/v1/sandbox/tenants", json={"name": "x"})
            assert made.status_code == 201 and made.json()["ndr_events"] == 1
            key = made.json()["api_key"]
            web.post("/_fake/ndrs", json={"key": key, "ndrs": [{**row, "awb": "DLVS2"}]}).raise_for_status()
            web.headers["Authorization"] = f"Bearer {key}"
            web.post("/_fake/faults", json={"kind": "lose_reply", "on": "reattempt"}).raise_for_status()
            with pytest.raises(httpx.RemoteProtocolError):
                write(web, "reattempt", BOOK, "k1", "DLVS2")
            assert write(web, "reattempt", BOOK, "k1", "DLVS2").status_code == 200
            shipment = web.get(f"/_fake/shipments/DLVS2?key={key}").json()
            assert [e["event"] for e in shipment["timeline"]] == ["DELIVERY_FAILED", "REATTEMPT_SCHEDULED"]
            assert len(web.get(f"/_fake/shipments?key={key}").json()) == 2
            assert key not in json.dumps(web.get("/_fake/calls").json())
            assert web.post("/_fake/faults", json={"kind": "rain"}).status_code == 400
            assert web.get("/_fake/nothing").status_code == 404
    finally:
        server.shutdown()
        server.server_close()
