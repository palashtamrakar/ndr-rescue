"""Audio calls, from the customer's page. The desk's side is in tests/console/test_calling.py."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from core import calls, conversations, handoffs
from core.app import create_app

SDP = "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
ME = "human:Fatima"


@pytest.fixture
def web(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)
    with TestClient(create_app(ctx)) as client:
        yield client


@pytest.fixture
def phone(web, chat):
    """One customer page, with the calls it makes."""

    class Phone:
        def __init__(self):
            self.c = chat()
            self.home = f"/api/chat/{self.c.row['public_token']}"

        def ring(self, sdp=SDP):
            r = web.post(f"{self.home}/call", json={"sdp": sdp})
            self.id = r.json().get("id")
            return r

        def beat(self):
            return web.post(f"{self.home}/call/{self.id}/beat").json()

        def hang_up(self, **body):
            assert web.post(f"{self.home}/call/{self.id}/end", json=body).status_code == 200

        def open(self):
            return web.get(f"{self.home}/messages").json()["call"]

        def answer(self, by=ME):
            ctx = self.c.ctx
            with ctx.db.tx() as conn:
                return conversations.answer_call(conn, self.c.cid, UUID(self.id), SDP, by, ctx.clock.now())

        def on(self, seconds):
            """Both pages stay open for this long."""
            for _ in range(seconds // 5):
                self.c.wait(seconds=5)
                self.beat()
                with self.c.ctx.db.tx() as conn:
                    calls.beat(conn, self.c.cid, self.id, "operator", self.c.ctx.clock.now())

        @property
        def row(self):
            return self.c.rows(
                "SELECT * FROM voice_call WHERE conversation_id = %s ORDER BY started_at DESC"
            )[0]

    return Phone


def test_a_call_from_ringing_to_the_end(phone):
    p = phone()
    assert p.open() == {"servers": []} and p.ring().status_code == 200
    assert p.beat() == {"state": "ringing", "answer": None, "missed": False}
    assert (
        p.c.row["owner"] == "bot" and p.c.row["phase"] == "AWAITING_CUSTOMER"
    )  # a tap alone changes nothing
    assert p.answer()
    assert p.beat() == {"state": "live", "answer": SDP, "missed": False}
    assert (p.c.row["owner"], p.c.row["desk_reason"]) == (ME, "asked_human")
    p.on(60)
    p.hang_up()
    assert p.beat() == {"state": "ended", "answer": None, "missed": False}
    assert (p.row["offer"], p.row["answer"], p.row["ended_why"]) == (None, None, "customer")
    detail = p.c.rows("SELECT detail FROM event WHERE conversation_id = %s AND kind = 'call_ended'")[0][
        "detail"
    ]
    assert detail == {"why": "customer", "seconds": 60}


def test_nobody_answers_so_the_desk_writes_back(phone):
    p = phone()
    p.ring()
    for _ in range(10):
        p.c.wait(seconds=5)
        p.beat()
    assert p.beat()["missed"] and not p.answer()
    assert (p.c.row["phase"], p.c.row["desk_reason"]) == ("NEEDS_DESK", "asked_human")
    assert p.c.sent()[-1]["body"] == "No one could answer. Our team will reply here.\nOur team is here every day from 8 am to 9 pm."
    assert p.c.wait(seconds=30) == 0  # nothing keeps watching a call that is over


def test_hanging_up_while_it_rings_leaves_the_chat_with_the_bot(phone):
    p = phone()
    p.ring()
    p.hang_up()
    p.c.wait(minutes=1)
    assert p.c.row["phase"] == "AWAITING_CUSTOMER" and len(p.c.sent()) == 1
    assert "Booked" in p.c.text("1", "yes")


@pytest.mark.parametrize("side", ["customer", "operator"])
def test_a_page_that_is_gone_ends_the_call(phone, side):
    p = phone()
    p.ring()
    assert p.answer()
    other = "operator" if side == "customer" else "customer"
    for _ in range(5):
        p.c.wait(seconds=5)
        with p.c.ctx.db.tx() as conn:
            calls.beat(conn, p.c.cid, p.id, other, p.c.ctx.clock.now())
    assert (p.row["state"], p.row["ended_why"]) == ("ended", "lost")


def test_a_typed_stop_ends_the_call_and_no_new_one_can_start(phone):
    p = phone()
    p.ring()
    assert p.answer()
    p.c.say("stop")
    assert p.c.row["suppressed"] and p.row["ended_why"] == "stop"
    assert p.open() is None and p.ring().status_code == 409


def test_a_stop_while_it_rings_wins_over_the_answer(phone):
    p = phone()
    p.ring()
    p.c.say("stop")
    assert not p.answer() and p.c.row["owner"] == "bot"


@pytest.mark.usefixtures("overrides_on")
def test_the_stop_popup_ends_the_call_too(phone, ctx):
    p = phone()
    p.ring()
    assert p.answer()
    p.c.say("stop")
    assert p.row["ended_why"] == "stop" and p.open() is None and p.ring().status_code == 409
    assert ctx.chat.override_stop(p.c.cid, ME)
    assert p.ring().status_code == 200
    assert not p.answer("human:Ravi") and p.answer()
    p.hang_up()
    with ctx.db.tx() as conn:
        conversations.allow_override(conn, False, "human:Ritu", ctx.clock.now())
    assert p.open() is None and p.ring().status_code == 409


def test_a_stop_for_another_parcel_of_the_same_person_ends_it(phone, chat):
    p = phone()
    p.ring()
    assert p.answer()
    phone_of = p.c.rows(
        "SELECT e.id FROM ndr_event e JOIN conversation c ON c.ndr_event_id = e.id WHERE c.id = %s"
    )
    other = chat()
    other.rows(
        """UPDATE ndr_event SET phone_hash = (SELECT phone_hash FROM ndr_event WHERE id = %s)
           WHERE id = (SELECT ndr_event_id FROM conversation WHERE id = %s) RETURNING id""",
        phone_of[0]["id"],
        other.cid,
    )
    other.say("stop")
    assert p.row["ended_why"] == "stop"


def test_a_reloaded_page_starts_a_new_call(phone):
    p = phone()
    p.ring()
    first = p.id
    assert p.ring().status_code == 200 and p.id != first
    assert (
        p.c.rows("SELECT count(*) AS n FROM voice_call WHERE conversation_id = %s AND state <> 'ended'")[0][
            "n"
        ]
        == 1
    )


def test_what_is_refused(phone, web, make_ctx):
    p, other = phone(), phone()
    for bad in ("hello", SDP + "m=video 9 X\r\n", SDP + "m=application 9 X\r\n", "v=0" + "x" * 50_000):
        assert p.ring(bad).status_code == 422
    p.ring()
    assert web.post(f"{other.home}/call/{p.id}/beat").status_code == 404
    assert web.post(f"{other.home}/call/{p.id}/end", json={}).status_code == 200
    assert p.row["state"] == "ringing"  # another customer's link cannot end it
    for _ in range(calls.HOURLY - 1):
        assert p.ring().status_code == 200
    assert p.ring().status_code == 429


def test_calls_can_be_switched_off(phone, ctx):
    p = phone()
    object.__setattr__(ctx.settings, "calls_enabled", False)
    assert p.open() is None and p.ring().status_code == 409


def test_a_missed_call_does_not_hide_a_more_urgent_reason(phone, ctx):
    p = phone()
    p.c.say("don't call me now")  # maybe a STOP: a person has to look
    before = p.c.row["desk_reason"]
    with ctx.db.tx() as conn:
        handoffs.open(conn, p.c.cid, "stop_check", ctx.clock.now())
    assert before in (None, "stop_check", "unclear")
    p.ring()
    assert p.answer()
    assert p.c.row["desk_reason"] == "stop_check"
