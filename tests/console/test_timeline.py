from datetime import datetime, timedelta

from console import timeline
from core import events
from core.types import EVENT_KINDS, NotFound, TimelineEntry


def test_every_event_kind_in_order_with_its_source(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    awb = world.conv(cid)["awb"]
    assert set(timeline.EVENT) == EVENT_KINDS  # each has words of its own
    kinds = sorted(EVENT_KINDS)
    for kind in kinds:
        clock.advance(minutes=1)
        with ctx.db.tx() as conn:
            events.record(conn, kind, clock.now(), cid)
    clock.advance(minutes=1)
    world.write(cid, "address")
    theirs = ctx.courier.shipments[awb]["timeline"]
    theirs[-1] = TimelineEntry(clock.now(), "ADDRESS_UPDATED", "9 New Road, 411002")
    theirs.append(TimelineEntry(clock.now() - timedelta(minutes=5, seconds=30), "NEW_CODE", "9 New Road"))

    response = desk.get(f"/conversations/{cid}/timeline")
    data = response.json()
    entries = data["entries"]
    assert data["awb"] == awb and data["courier_problem"] is None
    times = [datetime.fromisoformat(e["at"]) for e in entries]
    assert times == sorted(times)

    ours = [e["kind"] for e in entries if e["source"] == "app"]
    assert ours[0] == "ndr_received" and ours[1 : len(kinds) + 1] == kinds
    assert ours[len(kinds) + 1 :] == ["customer_message", "write_prepared", "write_result"]
    courier = [e for e in entries if e["source"] == "courier"]
    assert [(e["kind"], e["detail"]) for e in courier] == [
        ("DELIVERY_FAILED", "CUSTOMER_NOT_REACHABLE"),
        ("NEW_CODE", "hidden"),
        ("ADDRESS_UPDATED", "hidden"),
    ]
    assert entries[0] == courier[0] and "New Road" not in response.text  # the failed attempt came first


def test_writes_show_tries_the_key_and_the_proof(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.write(cid)
    key = str(world.sql("SELECT idem_key FROM tms_write")[0]["idem_key"])
    response = desk.get(f"/conversations/{cid}/timeline")
    (write,) = [e for e in response.json()["entries"] if e["source"] == "ledger"]
    assert (write["title"], write["state"], write["tries"]) == ("Change: New delivery time", "succeeded", 1)
    assert write["key"] == key[-4:] and write["proof"] == "response" and key not in response.text


def test_the_timeline_covers_the_shipment_not_another_key(desk, ctx, make_chat, world):
    live, tester = make_chat(ctx, awb="SAME"), make_chat(ctx, mode="eval", awb="SAME")
    again = make_chat(ctx, awb="SAME")  # a second failed attempt of the same shipment
    world.customer(again, "hi")
    world.customer(tester, "hi")
    entries = desk.get(f"/conversations/{live}/timeline").json()["entries"]
    kinds = [e["kind"] for e in entries if e["source"] == "app"]
    assert kinds == ["ndr_received", "ndr_received", "customer_message"]


def test_our_rows_still_show_when_the_courier_is_down(desk, ctx, make_chat, world, monkeypatch):
    cid = make_chat(ctx)
    ctx.courier.down = True
    data = desk.get(f"/conversations/{cid}/timeline").json()
    assert "not answering" in data["courier_problem"]
    assert [e["kind"] for e in data["entries"]] == ["ndr_received"]

    def gone(*a, **kw):
        raise NotFound("awb")

    monkeypatch.setattr(ctx.courier, "get_shipment", gone)
    assert "no such shipment" in desk.get(f"/conversations/{cid}/timeline").json()["courier_problem"]
