"""Reads: the shapes in docs/tms-replies.md, the retries, and what may be written down."""

import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest

import courier
from core.secrets import ensure_tenant
from core.types import CourierDown, NotFound
from tests.courier.conftest import soon


@pytest.fixture
def ref(world):
    with world.ctx.db.tx() as conn:
        return ensure_tenant(conn, world.ctx.box, world.ctx.settings.tms_api_key, "live")


def test_ndr_and_shipment(world, ref):
    row = world.tms.add("DLVX1", attempted_at="2026-12-21T03:08:00.062Z", attempt_no=2,
                        customer={"name": "Test Person", "phone": "0000000001", "preferred_language": "ta"})  # fmt: skip
    n = world.courier.get_ndr(ref, "DLVX1", soon())
    assert (n.ndr_id, n.awb, n.brand, n.reason_code) == (
        "NDRDLVX1",
        "DLVX1",
        "Plum",
        "CUSTOMER_NOT_REACHABLE",
    )
    assert n.attempted_at == datetime(2026, 12, 21, 3, 8, 0, 62000, UTC) and n.attempt_no == 2
    assert (n.item_name, n.cod_amount, n.preferred_language, n.status) == ("Kurta", 399, "ta", "open")
    assert (n.customer_name, n.phone, n.address) == ("Test Person", "0000000001", row["address"])
    s = world.courier.get_shipment(ref, "DLVX1", soon())
    assert (s.status, s.payment_mode, s.opted_out, s.cod_amount) == ("NDR", "COD", False, 399)
    assert [(e.code, e.detail) for e in s.timeline] == [("DELIVERY_FAILED", "CUSTOMER_NOT_REACHABLE")]
    assert s.read_at == world.ctx.clock.now() and s.to_json()["next_attempt"] is None


def test_unknown_shipment_and_bad_key(world, ref):
    assert world.courier.get_ndr(ref, "NOPE", soon()) is None
    with pytest.raises(NotFound, match="awb"):
        world.courier.get_shipment(ref, "NOPE", soon())
    calls = len(world.tms.calls())
    for odd in ("../ndr", "a b", "", "x" * 100):
        assert world.courier.get_ndr(ref, odd, soon()) is None
        with pytest.raises(NotFound, match="awb"):
            world.courier.get_shipment(ref, odd, soon())
    assert len(world.tms.calls()) == calls  # an odd number never becomes a web address
    for key in ("wrong-key", "ключ", "line\nbreak"):
        with world.ctx.db.tx() as conn:
            bad = ensure_tenant(conn, world.ctx.box, key, "eval")
        with pytest.raises(NotFound, match="key"):
            world.courier.get_ndr(bad, "DLVX1", soon())


def test_a_closed_ndr_is_returned_as_closed(world, ref):
    cid, awb = world.chat()
    world.book(cid)
    assert world.courier.get_ndr(ref, awb, soon()).status == "closed"


def test_pincodes(world, ref):
    check = lambda pin: world.courier.check_pincode(ref, pin, soon())
    good = check("560038")
    assert good.valid and good.serviceable
    assert check("999999").valid and not check("999999").serviceable
    n = len(world.tms.calls("pincode"))
    assert not check("12345").valid and not check("५६००३८").valid and not check("56/038").valid
    assert check("560038") == good and len(world.tms.calls("pincode")) == n == 2  # kept for 10 minutes
    world.ctx.clock.advance(minutes=11)
    check("560038")
    assert len(world.tms.calls("pincode")) == 3


def test_a_pincode_check_can_be_put_on_a_timeline(world):
    cid, awb = world.chat()
    conv = world.row("conversation")
    world.courier.check_pincode(conv["tenant_ref"], "560038", soon(), conversation_id=cid)
    e = world.row("event", kind="pincode_checked")
    assert (e["awb"], e["detail"]) == (awb, {"valid": True, "served": True})


@pytest.mark.parametrize("fault", ["error_before", "garbage", "lose_reply", "limit"])
def test_a_read_is_tried_again(world, ref, fault):
    world.tms.add("DLVX1")
    world.tms.fail(fault, on="read", times=2, retry_after=2)
    assert world.courier.get_shipment(ref, "DLVX1", soon()).awb == "DLVX1"
    assert len(world.tms.calls("shipment")) == 3


def test_a_read_that_never_works_raises_courier_down(world, ref):
    world.tms.add("DLVX1")
    world.tms.fail("error_before", on="read", times=None)
    with pytest.raises(CourierDown):
        world.courier.get_shipment(ref, "DLVX1", soon())
    assert len(world.tms.calls()) == 4
    with pytest.raises(CourierDown):
        world.courier.get_shipment(ref, "DLVX1", soon(-1))
    assert len(world.tms.calls()) == 4
    world.tms.heal()
    world.tms.fail("limit", on="read", retry_after=60)
    with pytest.raises(CourierDown):  # Retry-After is longer than we may wait
        world.courier.get_shipment(ref, "DLVX1", soon())
    assert len(world.tms.calls()) == 5


@pytest.mark.parametrize(
    ("header", "seconds"),
    [("7", 7), ("Wed, 23 Dec 2026 04:30:09 GMT", 9), (None, 5), ("soon", 5), ("-3", 0)],
)
def test_retry_after(world, ref, header, seconds):
    reply = httpx.Response(429, headers={"Retry-After": header} if header else {}, json={})
    ctx = world.ctx
    ctx.courier = courier.build(ctx, transport=httpx.MockTransport(lambda request: reply))
    got = ctx.courier.client.once(ref, "GET", "/v1/ndr")
    assert (got.kind, got.wait) == ("limited", seconds)


@pytest.mark.parametrize(
    ("status", "body", "kind", "code"),
    [
        (500, {"error": {"code": "INTERNAL"}}, "unsure", "http_500"),
        (302, {}, "unsure", "http_302"),
        (408, {}, "unsure", "http_408"),
        (200, [], "unsure", "unreadable"),
        (404, {"error": {"code": "NOT_FOUND", "message": "x"}}, "refused", "NOT_FOUND"),
        (400, {"error": {"code": "14 Old Lane 9999999999"}}, "refused", "HTTP_400"),
        (418, None, "refused", "HTTP_418"),
    ],
)
def test_reply_kinds(world, ref, status, body, kind, code):
    ctx = world.ctx
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=body))
    ctx.courier = courier.build(ctx, transport=transport)
    got = ctx.courier.client.once(ref, "GET", "/v1/ndr")
    assert (got.kind, got.code) == (kind, code)


def test_no_personal_data_in_events_or_logs(world, caplog):
    caplog.set_level(logging.DEBUG)
    phone, street, pin = "0000054321", "77 Secret Street", "560077"
    cid, awb = world.chat(phone=phone)
    world.tms.fail("lose_reply", on="address", times=2)
    world.tms.fail("wrong_values", on="reattempt")
    assert world.book(cid, "address", line1=street, pincode=pin).state == "succeeded"
    world.book(cid)
    other, _ = world.chat(phone=phone)
    world.stop(other)
    world.courier.send_opt_out(other, soon())
    world.run_jobs(minutes=12)
    events = str([e["detail"] for e in world.rows("event")])
    writes = [
        {k: v for k, v in w.items() if k not in ("body", "idem_key", "id")} for w in world.rows("tms_write")
    ]
    keys = [str(w["idem_key"]) for w in world.rows("tms_write")]
    ours = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpcore"))
    assert "ALERT" in ours
    for secret in (phone, street, pin, world.ctx.settings.tms_api_key, *keys):
        assert secret not in events and secret not in ours and secret not in str(writes), secret


def test_a_slow_drip_does_not_hold_a_thread(world, ref, monkeypatch):
    class Drip(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(1000):
                now[0] += 1.0  # each byte takes a second, so no single wait is ever 3 seconds long
                yield b" "

    now = [0.0]
    monkeypatch.setattr("courier.client.time.monotonic", lambda: now[0])
    ctx = world.ctx
    ctx.courier = courier.build(
        ctx, transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Drip()))
    )
    ctx.courier.client._key(ref)
    assert ctx.courier.client.once(ref, "GET", "/v1/ndr").code == "timeout"
    assert timedelta(seconds=now[0]) < timedelta(seconds=6)
