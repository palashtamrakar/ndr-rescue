"""The conversation view, the handoff card, operator bookings and privacy."""

import re
from pathlib import Path

import pytest

from console.actions import _result_words
from console.card import NEXT
from core import handoffs
from core.types import WriteResult

WEB = Path(__file__).resolve().parents[2] / "src" / "console" / "web"
EVENING = {"date": "2026-12-24", "slot": "evening"}


def book(person, cid, op="reattempt", payload=None, agreed=True):
    return person.chat(cid, "actions", {"op": op, "payload": payload or EVENING, "agreed": agreed})


def test_customer_text_with_html_in_it_stays_text(desk, ctx, make_chat, world):
    cid = make_chat(ctx, customer_name="<script>alert(1)</script>")
    nasty = '<img src=x onerror="alert(1)"><b>bold</b>'
    world.customer(cid, nasty)
    response = desk.get(f"/conversations/{cid}")
    assert response.headers["content-type"] == "application/json"
    assert response.json()["messages"][0]["text"] == nasty
    assert nasty not in desk.web.get("/ops").text  # no page is built from customer text on the server
    script = (WEB / "app.js").read_text()
    for way_in in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "DOMParser"):
        assert way_in not in script


def test_the_view_shows_last_4_digits_and_the_customer_link(desk, ctx, make_chat, world):
    cid = make_chat(ctx, phone="9876543210")
    world.customer(cid, "my number is 9876543210")
    view = desk.view(cid)
    assert view["customer"]["phone"] == "••••3210" and view["messages"][0]["text"] == "my number is ••••3210"
    assert "9876543210" not in desk.get(f"/conversations/{cid}").text
    assert view["chat"]["customer_url"] == f"/c/{world.conv(cid)['public_token']}"


def test_opening_a_chat_is_noted_once(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    for _ in range(3):
        desk.get(f"/conversations/{cid}", opened=True)
    clock.advance(minutes=11)
    desk.get(f"/conversations/{cid}", opened=True)
    desk.get(f"/conversations/{cid}")
    assert len(world.sql("SELECT 1 FROM event WHERE kind = 'chat_opened'")) == 2


def test_the_card_says_why_what_is_done_and_what_is_not(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    ctx.chat.start(cid)
    world.write(cid, "address")
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, "fixed_no_slot", clock.now())
    card = desk.view(cid)["card"]
    assert card["why"] == "The address or payment was fixed, but no delivery slot is booked."
    assert card["next"] == "Offer two slots, then book the one they pick."
    assert card["done"][0].startswith("First message sent 23 Dec 10:00")
    assert card["done"][1].startswith("New address saved. Confirmed by the courier system")
    assert card["not_done"] == ["No new delivery booked and no return recorded."] and card["warnings"] == []
    assert desk.view(cid)["shipment"]["address"]["line1"] == "9 New Road"
    assert desk.view(cid)["shipment"]["payment_mode"] == "COD"
    world.write(cid, "payment_mode")
    assert desk.view(cid)["shipment"]["payment_mode"] == "PREPAID_PENDING"  # not what the NDR first said


def test_the_card_never_says_take_over_to_the_one_who_did(desk, ctx, make_chat):
    for reason in NEXT:
        cid = make_chat(ctx)
        with ctx.db.tx() as conn:
            handoffs.open(conn, cid, reason, ctx.clock.now())
        assert desk.view(cid)["card"]["next"] == NEXT[reason]
        desk.take(cid)
        assert "take over" not in desk.view(cid)["card"]["next"].lower(), reason


def test_the_card_warns_about_a_write_that_is_not_confirmed(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.write(cid, result=WriteResult("unknown"))
    card = desk.view(cid)["card"]
    assert "New delivery time sent, not confirmed yet." in card["not_done"]
    assert card["warnings"] == ["A write is still being confirmed. Do not book again."]
    assert card["next"] == "Wait for the courier's answer. Do not book again."


def test_an_operator_books_for_the_customer(desk, other, ctx, make_chat, world):
    cid = make_chat(ctx)
    early = book(desk, cid)
    assert early.status_code == 409 and ctx.courier.writes == []
    desk.take(cid)
    assert book(desk, cid, agreed=False).status_code == 422 and ctx.courier.writes == []
    assert book(other, cid).status_code == 409
    done = book(desk, cid)
    assert done.json()["state"] == "succeeded" and done.json()["message"].startswith("Done.")
    assert ctx.courier.writes == [(world.conv(cid)["awb"], "reattempt", EVENING)]
    proposal = world.sql("SELECT * FROM proposal")[0]
    assert (proposal["source"], proposal["confirmed_by"], proposal["status"]) == (
        "operator",
        "operator:Fatima",
        "committed",
    )
    assert world.conv(cid)["phase"] == "BOOKED" and world.conv(cid)["outcome"] == "booked"


def test_all_four_fixes(desk, ctx, make_chat):
    address = {"line1": "14 Example Street", "landmark": "water tank", "pincode": "560038"}
    for op, payload, saved in (
        ("address", {**address, "extra": "x"}, address),
        ("payment_mode", {"mode": "cod"}, {"mode": "prepaid"}),
        ("rto", {"reason": "not_ordered"}, {"reason": "not_ordered"}),
    ):
        cid = make_chat(ctx)
        desk.take(cid)
        response = book(desk, cid, op, payload)
        assert response.json()["state"] == "succeeded", response.text
        assert ctx.courier.writes[-1][1:] == (op, saved)
        assert bool(response.json()["payment_link"]) == (op == "payment_mode")


def test_only_a_confirmed_write_reads_as_success(desk, ctx, make_chat, world):
    for result, state, words in (
        (WriteResult("rejected", "BAD_DATE"), "rejected", "said no: it does not deliver on that day"),
        (WriteResult("unknown"), "unknown", "not confirmed yet"),
        (WriteResult("unknown", "mismatch"), "unknown", "different values"),
    ):
        cid = make_chat(ctx)
        desk.take(cid)
        ctx.courier.next_results = [result]
        response = book(desk, cid).json()
        assert response["state"] == state and words in response["message"]
        assert "Done" not in response["message"]


# The codes `commit()` gives with "refused" and "rejected", as the courier part lists them.
REFUSALS = (
    "cancelled not_current bad_slot past too_late sunday slot_started bad_payload no_landmark BAD_PINCODE "
    "NOT_SERVICEABLE already_booked returned ndr_closed already_prepaid OPTED_OUT write_open"
).split()


@pytest.mark.parametrize(
    "state,code",
    [("refused", c) for c in REFUSALS]
    + [("rejected", c) for c in ("BAD_PINCODE", "NOT_SERVICEABLE", "OPTED_OUT")],
)
def test_every_known_no_is_said_in_words(state, code):
    message = _result_words(WriteResult(state, code))
    assert message.startswith("Not sent: " if state == "refused" else "The courier system ")
    assert message not in (f"Not sent: {code}.", f"The courier system said no ({code}). Nothing changed.")
    assert ".." not in message and "Done" not in message


def test_a_refused_commit_leaves_no_read_back_behind(desk, ctx, make_chat, world, monkeypatch):
    cid = make_chat(ctx)
    desk.take(cid)
    monkeypatch.setattr(ctx.courier, "commit", lambda *a: WriteResult("refused", "cancelled"))
    answer = book(desk, cid).json()
    assert answer == {
        "state": "refused",
        "message": "Not sent: the chat changed hands or the customer opted out.",
        "payment_link": None,
        "tell": None,
    }
    assert world.sql("SELECT status FROM proposal")[0]["status"] == "void"


def test_no_second_booking_while_one_is_unsettled(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    ctx.courier.next_results = [WriteResult("unknown")]
    book(desk, cid)
    again = book(desk, cid)
    assert again.status_code == 409 and "not settled" in again.json()["detail"]
    assert len(world.sql("SELECT 1 FROM tms_write")) == 1
    assert desk.view(cid)["booking"]["locked"]


def test_bad_bookings_send_nothing(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    desk.take(cid)
    good = {"line1": "14 Example Street", "landmark": "water tank", "pincode": "560038"}
    bad = [
        ("reattempt", {"date": "2026-12-27", "slot": "evening"}),  # too far ahead
        ("reattempt", {"date": "2026-12-22", "slot": "evening"}),  # past
        ("reattempt", {"date": "2026-12-23", "slot": "morning"}),  # already started
        ("reattempt", {"date": "soon", "slot": "evening"}),
        ("reattempt", {"date": "2026-12-24", "slot": "night"}),
        ("address", {**good, "landmark": ""}),
        ("address", {**good, "pincode": "5600"}),
        ("address", {**good, "pincode": "999999"}),  # not served
        ("rto", {"reason": "bored"}),
    ]
    for op, payload in bad:
        assert book(desk, cid, op, payload).status_code == 422, payload
    assert book(desk, cid, "opt_out", {}).status_code in (422, 409)
    ctx.courier.down = True
    down = book(desk, cid, "address", good)
    assert down.status_code == 503 and "Nothing was sent" in down.json()["detail"]
    assert ctx.courier.writes == [] and world.sql("SELECT 1 FROM proposal") == []


def test_the_slots_offered_are_the_legal_ones(desk, ctx, make_chat):
    slots = desk.view(make_chat(ctx))["booking"]["slots"]
    days = {s["date"] for s in slots}
    assert days == {"2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26"}  # Sunday 27 is left out
    assert [s["slot"] for s in slots if s["date"] == "2026-12-23"] == ["afternoon", "evening"]


def test_the_bot_got_this_wrong(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    ctx.chat.start(cid)
    assert desk.post(f"/conversations/{cid}/flag", {"seq": 1}).status_code == 200
    assert desk.post(f"/conversations/{cid}/flag", {"seq": 9}).status_code == 404
    assert desk.view(cid)["messages"][0]["flagged"]
    assert world.sql("SELECT actor, detail FROM event WHERE kind = 'flagged'") == [
        {"actor": "human:Fatima", "detail": {"seq": 1}}
    ]


def test_a_maybe_stop_banner_in_a_chat_a_person_runs(desk, ctx, make_chat, world, clock):
    cid = make_chat(ctx)
    desk.take(cid)
    assert not desk.view(cid)["chat"]["maybe_stop"]
    clock.advance(minutes=1)
    world.reading(cid, status="pause", acts=[])
    assert desk.view(cid)["chat"]["maybe_stop"] and desk.view(cid)["stop"] is None  # no timer
    clock.advance(minutes=1)
    desk.say(cid, "Sorry to bother you.")
    assert not desk.view(cid)["chat"]["maybe_stop"]
    clock.advance(minutes=1)
    world.reading(cid, signals='{"stop_hint": true}')
    assert desk.view(cid)["chat"]["maybe_stop"]


def test_every_file_the_pages_name_is_served_from_our_own_address(desk):
    for page in ("app.html", "login.html"):
        files = re.findall(r'<(?:link|script)[^>]*?(?:href|src)="([^"]+)"', (WEB / page).read_text())
        assert "/ops/static/icon.svg" in files
        for file in files:
            assert file.startswith("/") and desk.web.get(file).status_code == 200, file
