"""The live list: every filter, 50 a page, and the queue order."""

import pytest

from core import handoffs


def listed(desk, **filters) -> list[str]:
    response = desk.get("/conversations", **filters)
    assert response.status_code == 200
    return [c["awb"] for c in response.json()["chats"]]


def to_desk(ctx, cid, reason):
    with ctx.db.tx() as conn:
        handoffs.open(conn, cid, reason, ctx.clock.now())


@pytest.mark.usefixtures("overrides_on")
def test_the_queue_order_and_oldest_first_in_each_group(desk, ctx, make_chat, world, clock):
    """Made in the reverse of the wanted order, so creation time cannot explain the result."""
    chats = {}

    def make(name, reason=None):
        clock.advance(minutes=1)
        chats[name] = make_chat(ctx, awb=name)
        if reason:
            to_desk(ctx, chats[name], reason)

    make("PLAIN_OLD")
    make("NO_REPLY", "no_reply")
    make("UNCLEAR", "unclear")
    make("REJECTED", "write_rejected")
    make("BRAND", "action_not_allowed")
    make("ASKED_LATER")
    make("CHANGE", "change_after_booking")
    make("NO_SLOT", "fixed_no_slot")
    make("UNKNOWN", "write_unknown")
    make("MAYBE_STOP", "stop_check")
    make("POPUP")
    make("PLAIN_NEW")
    clock.advance(minutes=1)
    to_desk(ctx, chats["ASKED_LATER"], "asked_human")  # an older chat, but it has waited less than CHANGE
    world.sql("UPDATE conversation SET stop_check = true WHERE id = %s", chats["MAYBE_STOP"])
    desk.take(chats["POPUP"])
    world.stop(chats["POPUP"])

    data = desk.get("/conversations").json()
    assert [c["awb"] for c in data["chats"]] == [
        "POPUP",
        "MAYBE_STOP",
        "UNKNOWN",
        "NO_SLOT",
        "CHANGE",
        "ASKED_LATER",
        "UNCLEAR",
        "REJECTED",
        "BRAND",
        "NO_REPLY",
        "PLAIN_OLD",
        "PLAIN_NEW",
    ]
    assert [data["groups"][c["group"]] for c in data["chats"]][::3] == [
        "May have said STOP",
        "No delivery time yet",
        "Other desk cases",
        "No reply",
    ]


def test_each_filter(desk, ctx, make_chat):
    make_chat(ctx, awb="BASE")
    booked = make_chat(ctx, awb="STATE")
    to_desk(ctx, make_chat(ctx, awb="DESK"), "unclear")
    make_chat(ctx, awb="REASON", reason_code="COD_NOT_READY")
    make_chat(ctx, awb="BRAND", brand="Plum")
    make_chat(ctx, awb="LANG", preferred_language="ta")
    make_chat(ctx, awb="TEST", mode="eval")
    with ctx.db.tx() as conn:
        conn.execute("UPDATE conversation SET phase = 'BOOKED' WHERE id = %s", (booked,))
    everything = {"BASE", "STATE", "DESK", "REASON", "BRAND", "LANG", "TEST"}

    assert set(listed(desk)) == everything
    assert listed(desk, state="BOOKED") == ["STATE"]
    assert listed(desk, desk_reason="unclear") == ["DESK"]
    assert listed(desk, failure_reason="COD_NOT_READY") == ["REASON"]
    assert listed(desk, brand="Plum") == ["BRAND"]
    assert listed(desk, language="ta") == ["LANG"]
    assert listed(desk, mode="test") == ["TEST"]
    assert set(listed(desk, mode="live")) == everything - {"TEST"}
    assert set(listed(desk, mode="anything")) == everything
    assert listed(desk, brand="Plum", language="ta") == []
    assert listed(desk, brand="x' OR '1'='1") == []

    options = desk.get("/conversations").json()["options"]
    assert set(options) == {"state", "desk_reason", "failure_reason", "brand", "language", "mode", "who"}
    assert ["Plum", "Plum"] in options["brand"] and ["COD_NOT_READY", "Cash not ready"] in options[
        "failure_reason"
    ]


def test_fifty_a_page(desk, ctx, make_chat, clock):
    for n in range(53):
        clock.advance(seconds=1)
        make_chat(ctx, awb=f"AWB{n:03}")
    one, two = (desk.get("/conversations", page=p).json() for p in (1, 2))
    assert (one["total"], one["pages"], len(one["chats"]), len(two["chats"])) == (53, 2, 50, 3)
    assert one["chats"][0]["awb"] == "AWB000" and two["chats"][-1]["awb"] == "AWB052"
    assert desk.get("/conversations", page=99).json()["page"] == 2
    assert desk.get("/conversations", page=-1).json()["page"] == 1


def test_the_list_shows_no_full_phone_number(desk, ctx, make_chat, world):
    cid = make_chat(ctx)
    world.customer(cid, "call me on +91 98765 43210, pin 560038")
    (row,) = desk.get("/conversations").json()["chats"]
    assert row["last_text"] == "call me on ••••3210, pin 560038" and row["last_from_customer"]


def test_find_a_chat_by_part_of_its_number_or_name(desk, ctx, make_chat):
    make_chat(ctx, awb="FIND-ONE")
    other = make_chat(ctx, awb="OTHER-TWO")
    with ctx.db.tx() as conn:
        conn.execute(
            """UPDATE ndr_event SET customer_name = 'Asha 100%% Verma'
               WHERE id = (SELECT ndr_event_id FROM conversation WHERE id = %s)""",
            (other,),
        )
    assert listed(desk, find="find-") == ["FIND-ONE"]
    assert listed(desk, find="  verma ") == ["OTHER-TWO"]
    assert listed(desk, find="0% v") == ["OTHER-TWO"]  # letters as they are, never a pattern
    assert listed(desk, find="%") == ["OTHER-TWO"] and listed(desk, find="nobody") == []
    assert listed(desk, find="two", state="BOOKED") == []  # together with the filters
    assert len(listed(desk, find="\0 ")) == 2
