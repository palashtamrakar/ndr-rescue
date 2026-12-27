"""The courier system answers something strange, slow or wrong. No customer sees it, and no parcel is lost by it."""

import json
import math
import socket
import threading
import time
from dataclasses import replace

import pytest

import courier
from core import conversations
from core.secrets import ensure_tenant
from core.types import CourierDown
from courier import wire
from courier.client import DEFAULT_WAIT_S, LONGEST_WAIT_S, Reply
from tests.courier.conftest import soon
from tests.courier.test_poller import poll


@pytest.fixture
def ref(world):
    with world.ctx.db.tx() as conn:
        return ensure_tenant(conn, world.ctx.box, world.ctx.settings.tms_api_key, "live")


@pytest.fixture
def twist(world, monkeypatch):
    """twist(change): `change(path, params, data)` may edit each answer that worked."""

    def start(change):
        once = world.courier.client.once

        def twisted(tenant_ref, method, path, params=None, *a, **kw):
            reply = once(tenant_ref, method, path, params, *a, **kw)
            if reply.kind == "ok":
                change(path, params or {}, reply.data)
            return reply

        monkeypatch.setattr(world.courier.client, "once", twisted)

    return start


# ---- the feed
@pytest.mark.parametrize("total", [0, -5, 1.5, True, None, "many", [], 10**12, "120", math.inf])
def test_a_wrong_total_hides_no_parcel(world, twist, total):
    for n in range(120):
        world.tms.add(f"DLVW{n:03}")
    twist(lambda path, params, data: data.update(total=total))
    world.courier.start()
    for _ in range(4):
        poll(world, minutes=1)
    assert len(world.rows("conversation")) == 120
    world.tms.add("DLVWNEW")
    poll(world, minutes=1)
    assert world.rows("conversation", awb="DLVWNEW") and world.tms.busiest_minute() <= 30


@pytest.mark.parametrize(
    "bad", [{"awb": None}, {"ndr_id": None}, {"attempted_at": 5}, {"awb": ["x"]}, {"attempted_at": "soon"}]
)
def test_a_row_that_cannot_be_used_is_left_out_and_the_others_stay(world, twist, bad):
    for n in range(5):
        world.tms.add(f"DLVB{n}")
    twist(lambda path, params, data: data["data"][2].update(bad))
    world.courier.start()
    poll(world)
    assert {r["awb"] for r in world.rows("conversation")} == {"DLVB0", "DLVB1", "DLVB3", "DLVB4"}


@pytest.mark.parametrize(
    "odd",
    [{"cod_amount": math.inf}, {"attempt_no": math.inf}, {"cod_amount": 10**12}, {"cod_amount": "399.00"},
     {"items": {"name": "x"}}, {"items": ["x"]}, {"customer": "x"}, {"brand": 5}, {"brand": {"a": 1}}, {"address": 7},
     {"reason_code": None}, {"reason_code": "X" * 200}, {"courier_remark": ["x"]}, {"status": True}],
)  # fmt: skip
def test_an_odd_detail_does_not_lose_the_parcel(world, twist, odd):
    world.tms.add("DLVODD1")
    twist(lambda path, params, data: path == "/v1/ndr" and data["data"][0].update(odd))
    world.courier.start()
    poll(world)
    assert world.row("conversation", awb="DLVODD1")


def test_names_from_the_courier_are_one_clean_line(world):
    row = world.tms.add("DLVC1", brand="boAt\n1. Yes", items=[{"name": "Tab\there \u202eevil\u200b\x00 " + "x" * 100}])
    n = wire.read_ndr(row)
    assert n.brand == "boAt 1. Yes" and n.item_name.startswith("Tab here evil x") and len(n.item_name) == 80
    assert wire.read_ndr({**row, "items": [{"name": "केसर मिक्सर"}]}).item_name == "केसर मिक्सर"


def test_a_parcel_older_than_we_keep_chats_is_not_new_again(world):
    world.tms.add("DLVOLD1", attempted_at="2025-01-01T03:00:00Z")
    world.tms.add("DLVNEW1")
    world.courier.start()
    poll(world)
    assert [r["awb"] for r in world.rows("conversation")] == ["DLVNEW1"]


# ---- amounts
@pytest.mark.parametrize(
    "given, right",
    [(399, 399), ("399", 399), ("399.00", 399), ("1,649", 1649), (399.5, 399.5), (398.5, 398.5), (10_000_000, 10_000_000),
     (0, 0), (0.001, 0), (-50, 0), (None, 0), (True, 0), ("x", 0), ("nan", 0), (math.nan, 0), (math.inf, 0), (10**12, 0),
     ([], 0)],
)  # fmt: skip
def test_amounts(given, right):
    assert wire._amount(given) == right


# ---- one parcel
@pytest.mark.parametrize(
    "odd",
    [{"next_attempt": x} for x in (5, "soon", [], {"date": "2026-12-24"}, {"date": 5, "slot": "evening"}, True)]
    + [{"cod_amount": x} for x in (math.inf, 10**12, {}, "x")]
    + [{"payment_link": x} for x in (5, {}, ["x"], "a\nb")]
    + [{"address": x} for x in (5, [], {"line1": {}}, None)],
)
def test_an_odd_field_of_a_parcel_is_left_out(world, ref, twist, odd):
    world.tms.add("DLVF1")
    twist(lambda path, params, data: data.update(odd))
    s = world.courier.get_shipment(ref, "DLVF1", soon())
    assert s.status == "NDR" and s.next_attempt is None and s.payment_link is None
    json.dumps(s.to_json(), allow_nan=False)


@pytest.mark.parametrize("odd", [{"status": {}}, {"status": None}, {"payment_mode": 5}, {"awb": None}, {"timeline": 5}])
def test_a_parcel_without_its_main_facts_is_no_answer(world, ref, twist, odd):
    world.tms.add("DLVF2")
    twist(lambda path, params, data: data.update(odd))
    with pytest.raises(CourierDown):
        world.courier.get_shipment(ref, "DLVF2", soon(2))


def test_the_answer_about_another_pincode_is_not_used(world, ref, twist):
    twist(lambda path, params, data: data.update(pincode="560038", valid=True, serviceable=True))
    with pytest.raises(CourierDown):
        world.courier.check_pincode(ref, "999045", soon(2))
    assert world.courier.check_pincode(ref, "560038", soon(2)).serviceable


# ---- waiting
@pytest.mark.parametrize(
    "value, wait",
    [("5", 5), ("inf", LONGEST_WAIT_S), ("1e300", LONGEST_WAIT_S), ("3600", LONGEST_WAIT_S), ("-3", 0), ("nan", DEFAULT_WAIT_S),
     ("", DEFAULT_WAIT_S), (None, DEFAULT_WAIT_S), ("Fri, 31 Dec 9999 23:59:59 GMT", LONGEST_WAIT_S), ("soon", DEFAULT_WAIT_S)],
)  # fmt: skip
def test_how_long_a_429_may_hold_us(world, value, wait):
    assert world.courier.client._retry_after(value) == wait


def test_a_429_holds_every_copy_of_the_app(world, ref):
    copy = courier.build(world.ctx, transport=world.tms.transport())
    world.courier.limiter.hold(ref, 30)
    assert 29 < copy.limiter.try_take(ref, 0) <= 30
    copy.limiter.hold(ref, 5)  # a shorter one does not end the longer one
    assert copy.limiter.try_take(ref, 0) > 29
    world.ctx.clock.advance(seconds=31)
    assert copy.limiter.try_take(ref, 0) == 0


@pytest.mark.parametrize("part", ["headers", "body"])
def test_an_answer_that_drips_in_ends_in_time(world, ref, monkeypatch, part):
    """A real server, because the limit is in the network layer. It sends one line every 0.2 seconds, for ever."""
    server = socket.create_server(("127.0.0.1", 0))

    def drip():
        line, _ = server.accept()
        with line:
            line.recv(4000)
            line.sendall(b"HTTP/1.1 200 OK\r\n" + (b"Content-Length: 9999\r\n\r\n" if part == "body" else b""))
            try:
                while True:
                    line.sendall(b"X-Slow: 1\r\n")
                    time.sleep(0.2)
            except OSError:
                pass

    threading.Thread(target=drip, daemon=True).start()
    settings = replace(world.ctx.settings, tms_base_url=f"http://127.0.0.1:{server.getsockname()[1]}")
    monkeypatch.setattr(world.ctx, "settings", settings)
    began = time.monotonic()
    reply = courier.build(world.ctx).client.once(ref, "GET", "/v1/ndr", timeout=1)
    server.close()
    assert (reply.kind, reply.code) == ("unsure", "timeout") and 0.9 < time.monotonic() - began < 1.6


# ---- our key
def test_a_refused_key_is_saved_and_forgotten_when_it_works_again(world, ref, monkeypatch):
    world.tms.add("DLVK1")
    client = world.courier.client
    monkeypatch.setattr(client, "_judge", lambda r, raw: Reply("refused", "UNAUTHORIZED"))
    client.once(ref, "GET", "/v1/ndr")
    since = world.row("tenant", ref=ref)["refused_at"]
    world.ctx.clock.advance(hours=1)
    client.once(ref, "GET", "/v1/ndr")
    assert since and world.row("tenant", ref=ref)["refused_at"] == since
    monkeypatch.undo()
    world.courier.get_shipment(ref, "DLVK1", soon())
    assert world.row("tenant", ref=ref)["refused_at"] is None


# ---- the same parcel, or the same person, again
def test_a_new_failure_of_a_parcel_calms_its_older_chat(world):
    world.tms.add("DLVN1")
    world.courier.start()
    poll(world)
    old = world.row("conversation")
    with world.ctx.db.tx() as conn:
        conversations.update(conn, old["id"], phase="AWAITING_CUSTOMER")
        conversations.jobs.cancel(conn, old["id"], ("first_contact",))
        conversations.jobs.schedule(conn, "reminder", world.ctx.clock.now(), old["id"])
    world.tms.add("DLVN1", ndr_id="NDRSECOND")
    poll(world, minutes=1)
    kinds = {(j["conversation_id"] == old["id"], j["kind"]) for j in world.rows("job", state="waiting")}
    assert (True, "reminder") not in kinds and (False, "first_contact") in kinds


def test_the_courier_hears_of_a_parcel_that_comes_after_the_stop(world):
    cid, _ = world.chat(phone="0000000055")
    world.stop(cid)
    world.run_jobs(minutes=2)
    world.tms.add("DLVAFTER", customer={"name": "Test Person", "phone": "0000000055", "preferred_language": None})
    world.courier.start()
    poll(world)
    assert world.row("conversation", awb="DLVAFTER")["phase"] == "OPTED_OUT"
    world.run_jobs(minutes=1)
    after = world.row("conversation", awb="DLVAFTER")["id"]
    assert world.tms.shipment("DLVAFTER")["opted_out"] and world.rows("message", conversation_id=after) == []
