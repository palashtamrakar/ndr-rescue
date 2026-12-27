"""Section 9 and the Courier row of section 17: no fault may cause a second booking or a false success."""

import random
import threading
from dataclasses import replace
from datetime import timedelta

import pytest

import courier
from core import conversations, messages, proposals
from core.types import WriteResult
from tests.courier.conftest import PAYLOADS, soon
from tools.fake_tms.server import Server

STATUS_AFTER = {
    "reattempt": "BOOKED",
    "address": "SLOT_OFFERED",
    "payment_mode": "SLOT_OFFERED",
    "rto": "RETURNING",
}


@pytest.mark.parametrize("op", PAYLOADS)
def test_each_write_works_and_leaves_a_full_record(world, op):
    cid, awb = world.chat()
    got = world.book(cid, op)
    assert (got.state, got.code) == ("succeeded", None)
    assert bool(got.payment_link) == (op == "payment_mode")
    w = world.row("tms_write")
    assert (w["state"], w["attempts"], w["proof"], w["revision"]) == ("succeeded", 1, "response", 1)
    assert w["body"] == PAYLOADS[op] and w["settled_at"] and w["lease_until"] is None
    assert [e["code"] for e in w["baseline"]] == ["DELIVERY_FAILED"]
    sent = world.tms.calls(op)
    assert [c["idem"] for c in sent] == [str(w["idem_key"])] and sent[0]["body"] == PAYLOADS[op]
    assert world.row("proposal")["status"] == "committed"
    conv = world.row("conversation")
    assert conv["phase"] == STATUS_AFTER[op]
    assert conv["outcome"] == {"reattempt": "booked", "rto": "returned"}.get(op)
    kinds = [e["kind"] for e in world.rows("event") if e["kind"].startswith("write_")]
    assert kinds == ["write_prepared", "write_attempt", "write_result"]
    assert world.run_jobs(minutes=30) == 0  # nothing is left to recover
    assert len(world.tms.timeline(awb)) == 2
    assert set(world.tms.open_transactions) == {0}


def test_reply_lost_after_success_leaves_one_booking(world):
    cid, awb = world.chat()
    world.tms.fail("lose_reply", on="reattempt")
    assert world.book(cid).state == "succeeded"
    assert world.tms.bookings(awb) == ["2026-12-24 evening"]
    assert len(world.keys()) == 2 and len(set(world.keys())) == 1
    assert world.row("tms_write")["proof"] == "same_key_replay"


@pytest.mark.parametrize("op", PAYLOADS)
def test_reply_lost_every_time_is_found_by_reading_back(world, op):
    cid, awb = world.chat()
    world.tms.fail("lose_reply", on=op, times=None)
    got = world.book(cid, op)
    assert got.state == "succeeded" and bool(got.payment_link) == (op == "payment_mode")
    assert len(world.keys(op)) == 3 and len(set(world.keys(op))) == 1
    assert len(world.tms.timeline(awb)) == 2
    assert world.row("tms_write")["proof"] == "read_back"


@pytest.mark.parametrize("fault", ["error_before", "error_after", "garbage", "lose_request"])
def test_one_bad_answer_is_tried_again_with_the_same_key(world, fault):
    cid, awb = world.chat()
    world.tms.fail(fault, on="reattempt")
    assert world.book(cid).state == "succeeded"
    assert len(world.tms.bookings(awb)) == 1
    assert len(world.keys()) == 2 and len(set(world.keys())) == 1


def test_a_429_is_waited_for_when_there_is_time(world, clock):
    cid, awb = world.chat()
    world.tms.fail("limit", on="reattempt", retry_after=7)
    began = clock.now()
    assert world.book(cid).state == "succeeded"
    assert clock.now() - began >= timedelta(seconds=7)
    assert len(world.tms.bookings(awb)) == 1 and len(set(world.keys())) == 1
    assert world.row("tms_write")["proof"] == "response"  # a 429 did nothing, so this was no replay


def test_a_long_429_goes_to_the_job(world):
    cid, awb = world.chat()
    world.tms.fail("limit", on="reattempt", retry_after=50)
    got = world.book(cid)
    assert (got.state, got.code) == ("unknown", None)
    assert world.row("conversation")["phase"] == "WRITING" and world.tms.bookings(awb) == []
    assert world.run_jobs(seconds=15) == 1 and world.tms.bookings(awb) == []  # still held
    world.run_jobs(seconds=60)
    assert world.tms.bookings(awb) == ["2026-12-24 evening"] and len(set(world.keys())) == 1
    assert world.ctx.chat.settled == [(cid, WriteResult("succeeded", None, None, got.write_id))]


class Killed(BaseException):
    """The process ended here: nothing after this line ran."""


def test_killed_between_success_and_saving(world, monkeypatch):
    cid, awb = world.chat()
    p = world.propose(cid)
    writes = world.courier.writes

    def die(*a, **kw):
        raise Killed

    with monkeypatch.context() as m:
        m.setattr(writes, "_settle", die)
        with pytest.raises(Killed):
            world.commit(p)
    assert world.row("tms_write")["state"] == "sending" and len(world.tms.bookings(awb)) == 1
    assert world.commit(p) == WriteResult("unknown", "in_progress", None, world.row("tms_write")["id"])
    world.run_jobs(seconds=20)
    assert world.row("tms_write")["state"] == "sending"  # the dead turn still holds it
    world.run_jobs(seconds=20)
    w = world.row("tms_write")
    assert (w["state"], w["proof"]) == ("succeeded", "read_back")
    assert len(world.tms.bookings(awb)) == 1 and len(world.keys()) == 1
    assert [r.state for _, r in world.ctx.chat.settled] == ["succeeded"]


def test_killed_before_sending(world, monkeypatch):
    cid, awb = world.chat()
    p = world.propose(cid)

    def die(*a, **kw):
        raise Killed

    with monkeypatch.context() as m:
        m.setattr(world.courier.writes, "_check", die)
        with pytest.raises(Killed):
            world.commit(p)
    assert world.row("tms_write")["state"] == "prepared" and world.keys() == []
    world.run_jobs(seconds=40)
    assert world.row("tms_write")["state"] == "succeeded" and len(world.tms.bookings(awb)) == 1


def test_start_picks_up_a_write_whose_job_is_gone(world, monkeypatch):
    cid, awb = world.chat()
    world.tms.fail("lose_reply", on="any", times=None)
    assert world.book(cid).state == "unknown"
    world.tms.heal()
    with world.ctx.db.tx() as conn:
        conn.execute("DELETE FROM job")
        conn.execute("UPDATE tms_write SET state = 'sending'")
    world.courier.start()
    world.courier.start()
    assert len(world.rows("job", kind="recover_write")) == 1
    world.run_jobs()
    assert world.row("tms_write")["state"] == "succeeded" and len(world.tms.bookings(awb)) == 1


def test_the_chat_is_told_again_if_we_died_before_telling_it(world, monkeypatch):
    cid, _ = world.chat()
    world.tms.fail("lose_reply", on="any", times=None)
    world.book(cid)
    world.tms.heal()
    told = []

    def tell(cid, result):
        told.append(result.state)
        if len(told) == 1:
            raise RuntimeError("died here")

    monkeypatch.setattr(world.ctx.chat, "on_write_settled", tell)
    world.run_jobs(seconds=15)
    world.run_jobs(seconds=30)
    world.run_jobs(minutes=30)
    assert told == ["succeeded", "succeeded"]


def test_two_commits_at_once_give_one_write(world):
    cid, awb = world.chat()
    p, results, gate = world.propose(cid), [], threading.Barrier(6)

    def go():
        gate.wait()
        results.append(world.commit(p))

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(world.tms.bookings(awb)) == 1 and len(world.rows("tms_write")) == 1
    states = sorted((r.state, r.code) for r in results if r.state != "succeeded")
    assert len(states) == 5 and set(states) <= {("unknown", "in_progress"), ("refused", "not_current")}


def test_two_chats_about_one_shipment_give_one_booking(world):
    """A test hook may start a second chat for the same shipment."""
    a, awb = world.chat("DLVSAME", mode="eval", ndr_id="NDRSAME")
    b, _ = world.chat("DLVSAME", mode="eval", ndr_id="NDRSAME")
    world.tms.load([{**world.tms.tenant().by_awb[awb]}], key="tester-key")
    pa, pb = world.propose(a), world.propose(b, slot="morning")
    results, gate = [], threading.Barrier(2)

    def go(p):
        gate.wait()
        results.append(world.commit(p))

    threads = [threading.Thread(target=go, args=(p,)) for p in (pa, pb)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(world.tms.bookings(awb, "tester-key")) == 1
    assert sorted(r.state for r in results) == ["refused", "succeeded"]
    assert {r.code for r in results} <= {None, "write_open", "already_booked"}


def test_other_values_are_never_a_success(world, caplog):
    cid, awb = world.chat()
    world.tms.fail("wrong_values", on="reattempt")
    got = world.book(cid)
    assert (got.state, got.code) == ("unknown", "mismatch")
    conv = world.row("conversation")
    assert (conv["phase"], conv["desk_reason"], conv["outcome"]) == ("NEEDS_DESK", "write_unknown", None)
    assert world.row("tms_write")["state"] == "needs_human" and "ALERT" in caplog.text
    assert world.run_jobs(minutes=30) == 0 and len(world.keys()) == 1


def test_evening_morning_evening_uses_a_new_key_each_time(world):
    """The TMS replays the first result for a repeated key, so a key made from the values would fail here."""
    cid, awb = world.chat()
    a = world.book(cid, "address", line1="1 First Road")
    b = world.book(cid, "address", line1="2 Second Road")
    c = world.book(cid, "address", line1="1 First Road")
    assert [r.state for r in (a, b, c)] == ["succeeded"] * 3
    assert world.tms.shipment(awb)["address"]["line1"] == "1 First Road"
    assert len(set(world.keys("address"))) == 3
    assert sorted(w["revision"] for w in world.rows("tms_write")) == [1, 2, 3]


# ---- our own checks
def test_rules_the_tms_does_not_check(world, clock):
    cid, awb = world.chat()
    bad = [
        ("reattempt", {"date": "2026-12-23", "slot": "morning"}, "slot_started"),
        ("reattempt", {"date": "2026-12-22"}, "past"),
        ("reattempt", {"date": "2026-12-27"}, "too_late"),
        ("reattempt", {"slot": "night"}, "bad_slot"),
        ("reattempt", {"date": "soon"}, "bad_payload"),
        ("reattempt", {"date": "20261224"}, "bad_payload"),
        ("address", {"landmark": " "}, "no_landmark"),
        ("address", {"line1": ""}, "bad_payload"),
        ("address", {"pincode": "12345"}, "BAD_PINCODE"),
        ("address", {"pincode": "999999"}, "NOT_SERVICEABLE"),
        ("rto", {"reason": "bored"}, "bad_payload"),
        ("payment_mode", {"mode": "cash"}, "bad_payload"),
    ]
    for op, payload, code in bad:
        got = world.book(cid, op, **payload)
        assert (got.state, got.code) == ("refused", code), payload
        assert world.row("conversation")["phase"] == "AWAITING_CONFIRMATION"
    clock.advance(days=1)  # Sunday 27 December is now inside the window
    assert world.book(cid, date="2026-12-27").code == "sunday"
    assert world.tms.calls("write") == [] and len(world.tms.timeline(awb)) == 1
    assert world.book(cid, date="2026-12-26").state == "succeeded"  # a new proposal works after any refusal


@pytest.mark.parametrize(
    ("change", "op", "code"),
    [
        ({"status": "RTO_CONFIRMED"}, "reattempt", "returned"),
        ({"status": "REATTEMPT_SCHEDULED"}, "reattempt", "already_booked"),
        ({"status": "DELIVERED"}, "rto", "ndr_closed"),
        ({"payment_mode": "PREPAID_PENDING"}, "payment_mode", "already_prepaid"),
    ],
)
def test_the_shipment_changed_since_the_read_back(world, change, op, code):
    cid, awb = world.chat()
    world.tms.tenant().shipments[awb].update(change)
    got = world.book(cid, op)
    assert (got.state, got.code) == ("refused", code)
    assert world.tms.calls("write") == []
    assert world.row("proposal")["status"] == "void"
    world.propose(cid)  # the chat can make a new one


def test_opted_out_in_the_tms_silences_the_chat(world):
    cid, awb = world.chat()
    world.tms.tenant().shipments[awb]["opted_out"] = True
    got = world.book(cid)
    assert (got.state, got.code) == ("refused", "OPTED_OUT") and world.tms.calls("write") == []
    assert world.row("conversation")["phase"] == "OPTED_OUT"
    assert world.row("opt_out")["tms_confirmed_at"] is not None
    with world.ctx.db.tx() as conn:
        assert messages.send(conn, cid, "hello", world.ctx.clock.now()) is None


def test_opted_out_between_our_check_and_the_write(world):
    cid, awb = world.chat()
    shipment = world.tms.tenant().shipments[awb]
    world.tms.on_call = lambda: shipment.update(opted_out=bool(world.tms.calls("shipment")))
    got = world.book(cid)
    assert (got.state, got.code) == ("rejected", "OPTED_OUT")
    assert world.row("conversation")["suppressed"] and world.tms.bookings(awb) == []


def test_the_tms_says_no(world):
    cid, awb = world.chat()
    world.tms.fail("refuse", on="address", code="NOT_SERVICEABLE")
    got = world.book(cid, "address")
    assert (got.state, got.code) == ("rejected", "NOT_SERVICEABLE")
    assert world.row("conversation")["phase"] == "COLLECTING"
    assert world.book(cid, "address", pincode="411046").state == "succeeded"
    assert len(set(world.keys("address"))) == 2


def test_any_other_no_goes_to_the_desk(world):
    cid, awb = world.chat()
    del world.tms.tenant().shipments[awb]
    got = world.book(cid)
    assert (got.state, got.code) == ("rejected", "NOT_FOUND")
    assert world.row("conversation")["desk_reason"] == "write_rejected"


def test_a_no_after_a_lost_yes_is_checked(world):
    """The first try worked but its answer was lost. The second try gets a no: the booking is still real."""
    cid, awb = world.chat()
    world.tms.fail("lose_reply", on="reattempt")
    world.tms.fail("refuse", on="reattempt")
    assert world.book(cid).state == "succeeded"
    assert len(world.tms.bookings(awb)) == 1 and world.row("tms_write")["proof"] == "read_back"
    other, _ = world.chat()
    world.tms.fail("lose_request", on="reattempt")
    world.tms.fail("refuse", on="reattempt")
    assert world.book(other).state == "unknown"  # the first try may still arrive, so nobody is told "no" yet
    with pytest.raises(proposals.WriteInProgress):
        world.propose(other)
    world.tms.fail("refuse", on="reattempt", times=None)
    while world.row("tms_write", conversation_id=other)["state"] == "unknown":
        world.run_jobs(seconds=30)
    row = world.row("tms_write", conversation_id=other)
    assert (row["state"], row["error_code"]) == ("rejected", "BAD_DATE")
    assert world.ctx.clock.now() - row["created_at"] >= timedelta(minutes=2)


def test_a_first_try_that_arrives_after_the_no_is_still_found(world):
    """The first try is on its way for a minute. The second gets a no. "Nothing was changed" would be wrong."""
    cid, awb = world.chat()
    world.tms.fail("late", on="reattempt")
    world.tms.fail("refuse", on="reattempt")
    assert world.book(cid).state == "unknown" and world.tms.bookings(awb) == []
    assert world.tms.deliver_late() == 1
    world.run_jobs(seconds=30)
    assert world.row("tms_write")["state"] == "succeeded" and len(world.tms.bookings(awb)) == 1


def test_a_no_that_every_try_gets_is_final_at_once(world):
    cid, _ = world.chat()
    world.tms.fail("lose_request", on="address")
    world.tms.fail("refuse", on="address", code="NOT_SERVICEABLE")
    assert (got := world.book(cid, "address")).state == "rejected" and got.code == "NOT_SERVICEABLE"


# ---- STOP and takeover
def test_stop_or_takeover_before_the_first_send(world):
    for act in (world.stop, world.take_over):
        cid, awb = world.chat()
        p = world.propose(cid)
        world.tms.on_call = lambda act=act, cid=cid: (
            world.row("conversation", id=cid)["owner_epoch"] or act(cid)
        )
        got = world.commit(p)
        assert (got.state, got.code) == ("refused", "cancelled" if act == world.stop else "taken_over")
        assert world.tms.bookings(awb) == [] and world.keys() == []
        assert world.row("conversation", id=cid)["phase"] != "WRITING"
        assert world.row("proposal", conversation_id=cid)["status"] == "void"
        world.tms.on_call = None


def test_who_takes_the_chat_can_book_at_once(world):
    """The courier was down, so the customer's yes is saved but was never sent. The operator decides again."""
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="read", times=None)
    assert world.book(cid).state == "unknown" and world.row("tms_write")["state"] == "prepared"
    world.tms.heal()
    world.take_over(cid)
    old = world.row("tms_write")
    assert (old["state"], old["error_code"]) == ("cancelled", "taken_over")
    assert world.commit(world.propose(cid, source="operator"), epoch=1, by="operator:Fatima").state == "succeeded"
    assert world.run_jobs(minutes=15) >= 0 and len(world.tms.bookings(awb)) == 1


def test_an_old_epoch_or_an_open_stop_popup_is_refused(world, clock):
    cid, awb = world.chat()
    p = world.propose(cid)
    world.take_over(cid)
    assert world.commit(p, epoch=0).code == "cancelled"
    with world.ctx.db.tx() as conn:
        conversations.request_stop(conn, cid, clock.now(), 10)
    assert world.commit(p, epoch=1).code == "cancelled"
    assert world.tms.calls() == []


def test_an_operator_books_with_the_same_function(world):
    cid, awb = world.chat()
    world.take_over(cid)
    p = world.propose(cid, source="operator")
    assert world.commit(p, epoch=1, by="operator:Fatima").state == "succeeded"
    assert world.row("event", kind="write_prepared")["actor"] == "operator:Fatima"
    assert world.row("conversation")["outcome"] == "booked"


def test_after_a_stop_a_sent_write_is_only_looked_at(world):
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=None)
    world.tms.sleep = lambda seconds: world.stop(cid)  # the STOP comes while we wait for the first answer
    assert world.book(cid).state == "unknown"
    assert len(world.keys()) == 1
    world.tms.heal()
    world.run_jobs(seconds=15)
    assert len(world.keys()) == 1 and world.row("tms_write")["state"] == "unknown"
    assert world.courier.send_opt_out(cid, soon()).state == "succeeded"
    world.run_jobs(minutes=2)
    w = world.row("tms_write", op="reattempt")
    assert (w["state"], w["error_code"]) == ("rejected", "OPTED_OUT")  # it can never arrive any more
    assert len(world.keys()) == 1 and world.tms.bookings(awb) == []


def test_a_takeover_lets_a_sent_write_finish(world):
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=None)
    assert world.book(cid).state == "unknown"
    world.take_over(cid)
    world.tms.heal()
    world.run_jobs(seconds=15)
    assert world.row("tms_write")["state"] == "succeeded" and len(world.tms.bookings(awb)) == 1


# ---- recovery
def test_recovery_reads_first_then_uses_the_same_key(world):
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=None)
    assert world.book(cid).state == "unknown"
    assert world.row("tms_write")["error_code"] == "timeout"
    with world.ctx.db.tx() as conn, pytest.raises(proposals.WriteInProgress):
        proposals.create(conn, cid, "rto", PAYLOADS["rto"], "customer", world.ctx.clock.now())
    before = len(world.tms.calls())
    world.tms.heal()
    world.run_jobs(seconds=15)
    assert [c["op"] for c in world.tms.calls()[before:]] == ["shipment", "reattempt"]
    assert len(world.tms.bookings(awb)) == 1 and len(set(world.keys())) == 1
    assert world.ctx.chat.settled[0][1].state == "succeeded"


def test_recovery_sends_nothing_when_it_cannot_read(world):
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=3)
    world.tms.on_call = lambda: len(world.keys()) == 3 and world.tms.fail("error_before", on="read", times=5)
    world.book(cid)
    world.tms.on_call = None
    n = len(world.keys())
    world.tms.fail("error_before", on="read", times=None)
    world.run_jobs(seconds=15)
    assert len(world.keys()) == n and world.row("tms_write")["error_code"] == "no_read"
    world.tms.heal()
    world.run_jobs(minutes=1)
    assert len(world.tms.bookings(awb)) == 1


def test_a_write_that_is_being_worked_on_is_left_alone(world, clock):
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=3)
    world.book(cid)
    n, w = len(world.tms.calls()), world.row("tms_write")
    until = clock.now() + timedelta(seconds=30)
    with world.ctx.db.tx() as conn:
        conn.execute("UPDATE tms_write SET lease_until = %s", (until,))
    assert world.courier.job_handlers()["recover_write"]({"write_id": w["id"], "tries": 1}) == until
    assert len(world.tms.calls()) == n


def test_reading_back_needs_a_new_entry_not_only_equal_values(world):
    """The same address was saved before, so equal values say nothing about this write."""
    cid, awb = world.chat()
    assert world.book(cid, "address").state == "succeeded"
    world.tms.fail("lose_request", on="address", times=3)
    assert world.book(cid, "address").state == "unknown"
    world.run_jobs(seconds=15)
    assert len(world.tms.entries(awb, "ADDRESS_UPDATED")) == 2
    assert {w["state"] for w in world.rows("tms_write")} == {"succeeded"}


def test_the_slot_starts_before_the_job_can_send_it(world, clock):
    clock.advance(hours=2, minutes=58)  # 12:58, two minutes before the afternoon slot
    never_sent, a = world.chat()
    world.tms.fail("error_before", on="read", times=None)
    assert world.book(never_sent, date="2026-12-23", slot="afternoon").state == "unknown"
    world.tms.heal()
    sent, b = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=3)
    assert world.book(sent, date="2026-12-23", slot="afternoon").state == "unknown"
    n = len(world.keys())
    with world.ctx.db.tx() as conn:  # both jobs come late
        conn.execute("UPDATE job SET run_at = run_at + interval '3 minutes' WHERE state = 'waiting'")
    world.run_jobs(minutes=4)
    assert world.tms.bookings(a) == world.tms.bookings(b) == [] and len(world.keys()) == n
    assert world.ctx.chat.settled[0][0] == never_sent and world.ctx.chat.settled[0][1].code == "slot_started"
    assert world.row("conversation", id=never_sent)["phase"] == "COLLECTING"
    assert world.row("tms_write", awb=b)["state"] == "unknown"  # sent once, so we only look


def test_a_slow_first_call_that_lands_late_does_no_harm(world):
    cid, awb = world.chat()
    world.tms.fail("late", on="reattempt", times=3)
    assert world.book(cid).state == "unknown" and world.tms.bookings(awb) == []
    world.run_jobs(seconds=15)
    assert world.tms.deliver_late() == 3
    assert len(world.tms.bookings(awb)) == 1


def test_recovery_gives_up_after_ten_minutes(world, clock):
    cid, awb = world.chat()
    world.tms.fail("error_before", on="reattempt", times=None)
    assert world.book(cid).state == "unknown"
    began, tries = clock.now(), len(world.keys())
    while not world.ctx.chat.settled:
        world.run_jobs(seconds=5)
        assert clock.now() - began < timedelta(minutes=11)
    assert clock.now() - began > timedelta(minutes=9)
    w, conv = world.row("tms_write"), world.row("conversation")
    assert (w["state"], w["error_code"]) == ("needs_human", "gave_up") and len(set(world.keys())) == 1
    assert (conv["phase"], conv["desk_reason"]) == ("NEEDS_DESK", "write_unknown")
    result = world.ctx.chat.settled[0][1]
    assert (result.state, result.code) == ("unknown", "gave_up")
    assert 4 <= len(world.keys()) - tries <= 9
    assert world.run_jobs(hours=1) == 0


def test_the_tms_is_down_from_the_start(world, clock):
    """Nothing was sent, so giving up frees the shipment for the operator."""
    cid, awb = world.chat()
    world.tms.fail("error_before", on="any", times=None)
    assert world.book(cid).state == "unknown"
    assert world.row("tms_write")["state"] == "prepared"
    for _ in range(130):
        world.run_jobs(seconds=5)
    assert world.keys() == []
    w = world.row("tms_write")
    assert (w["state"], w["error_code"]) == ("cancelled", "gave_up")
    assert world.row("conversation")["desk_reason"] == "write_unknown"
    assert [(r.state, r.code) for _, r in world.ctx.chat.settled] == [("unknown", "gave_up")]
    world.tms.heal()
    assert world.book(cid).state == "succeeded"


def test_someone_else_booked_while_ours_was_unknown(world):
    cid, awb = world.chat()
    world.tms.fail("lose_request", on="reattempt", times=None)
    assert world.book(cid).state == "unknown"
    world.tms.heal()
    body = b'{"date": "2026-12-25", "slot": "morning"}'
    path, auth = f"/v1/shipments/{awb}/reattempt", {"authorization": "Bearer test-tms-key"}
    assert world.tms.handle("POST", path, auth, body).status == 200
    world.run_jobs(seconds=15)
    assert world.tms.bookings(awb) == ["2026-12-25 morning"]
    assert world.row("tms_write")["state"] == "needs_human"
    assert world.ctx.chat.settled[0][1].code == "mismatch"


def test_no_time_left_saves_the_write_for_the_job(world):
    cid, awb = world.chat()
    got = world.commit(world.propose(cid), seconds=0)
    assert got.state == "unknown" and world.tms.calls() == []
    world.run_jobs(seconds=15)
    assert len(world.tms.bookings(awb)) == 1 and world.ctx.chat.settled[0][1].state == "succeeded"


# ---- opt-out
def test_opt_out_is_told_once_and_marked(world):
    cid, awb = world.chat()
    world.stop(cid)
    first = world.courier.send_opt_out(cid, 0)  # always tries, even with no time left
    assert first.state == "succeeded" and world.tms.shipment(awb)["opted_out"]
    assert world.courier.send_opt_out(cid, soon()) == first
    assert len(world.tms.calls("opt_out")) == 1
    assert world.row("opt_out")["tms_confirmed_at"] is not None
    assert world.tms.calls("shipment") == []  # a STOP does not wait for a check


def test_opt_out_is_tried_until_it_works(world, clock):
    cid, awb = world.chat()
    world.stop(cid)
    world.tms.fail("error_before", on="any", times=None)
    assert world.courier.send_opt_out(cid, soon()).state == "unknown"
    n = len(world.tms.calls("opt_out"))
    for _ in range(60):
        world.run_jobs(minutes=1)
    assert 12 <= len(world.tms.calls("opt_out")) - n <= 18  # after the first minutes, every 5
    assert world.ctx.chat.settled == [] and world.rows("handoff") == []
    world.tms.heal()
    world.run_jobs(minutes=6)
    assert world.tms.shipment(awb)["opted_out"] and len({c["idem"] for c in world.tms.calls("opt_out")}) == 1
    assert world.row("opt_out")["tms_confirmed_at"] is not None
    assert world.run_jobs(hours=2) == 0


def test_opt_out_is_not_blocked_by_an_unsettled_write(world):
    cid, awb = world.chat()
    world.tms.fail("lose_reply", on="reattempt", times=None)
    world.tms.fail("lose_request", on="shipment", times=0)
    world.tms.on_call = lambda: len(world.keys()) == 3 and world.tms.fail("lose_request", on="shipment")
    world.book(cid)
    world.stop(cid)
    world.tms.on_call = None
    assert world.courier.send_opt_out(cid, soon()).state == "succeeded"
    assert world.tms.shipment(awb)["opted_out"]


def test_opt_out_reply_lost_every_time_is_read_back(world):
    cid, awb = world.chat()
    world.stop(cid)
    world.tms.fail("lose_reply", on="opt_out", times=None)
    assert world.courier.send_opt_out(cid, soon()).state == "succeeded"
    assert world.row("tms_write")["proof"] == "read_back"


# ---- everything at once
@pytest.mark.parametrize("seed", range(6))
def test_random_faults_never_book_twice_or_claim_a_false_success(world, seed):
    rng = random.Random(seed)
    world.tms.fail_randomly(seed, lose_reply=0.15, lose_request=0.08, error_before=0.1, error_after=0.1,
                            limit=0.05, garbage=0.04, late=0.06)  # fmt: skip
    chats, ops = [], {}
    for _ in range(12):
        cid, awb = world.chat()
        op = rng.choice(list(PAYLOADS))
        ops[awb] = op
        chats.append((cid, awb, world.book(cid, op)))
        if rng.random() < 0.3:
            world.stop(cid)
            world.courier.send_opt_out(cid, soon())
        world.run_jobs(seconds=rng.randint(1, 30))
        world.tms.deliver_late()
    for _ in range(70):
        world.run_jobs(seconds=15)
        world.tms.deliver_late()
    world.tms.heal()
    world.run_jobs(minutes=6)
    entry = {"reattempt": "REATTEMPT_SCHEDULED", "address": "ADDRESS_UPDATED", "payment_mode": "PAYMENT_LINK_SENT",
             "rto": "RTO_CONFIRMED"}  # fmt: skip
    for cid, awb, _ in chats:
        w = [r for r in world.rows("tms_write", awb=awb) if r["op"] != "opt_out"][0]
        done = len(world.tms.entries(awb, entry[ops[awb]]))
        assert done <= 1
        assert w["state"] in ("succeeded", "needs_human", "cancelled", "rejected"), w["state"]
        if w["state"] == "succeeded":
            assert done == 1
        if w["state"] in ("cancelled", "rejected"):
            assert done == 0, (w["state"], w["error_code"])
        if world.row("conversation", id=cid)["suppressed"]:
            assert world.tms.shipment(awb)["opted_out"]
    keys = [(c["path"], c["idem"]) for c in world.tms.calls("write")]
    assert len({k for _, k in keys}) == len(
        {p for p, _ in keys}
    )  # one key for each write, however many tries
    assert world.tms.busiest_minute() <= 28
    assert set(world.tms.open_transactions) == {0}


def test_over_a_real_connection(world, monkeypatch):
    """Everything above runs without a network. This one uses real sockets: a dropped one, then a slow answer."""
    server = Server(port=0)
    server.tms = world.tms
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr("courier.client.CALL_S", 0.5)
    try:
        settings = replace(world.ctx.settings, tms_base_url=f"http://127.0.0.1:{server.server_port}")
        world.ctx.settings = settings
        world.courier = world.ctx.courier = courier.build(world.ctx)
        for fault, detail in (("lose_reply", {}), ("slow", {"seconds": 0.8})):
            cid, awb = world.chat()
            world.tms.fail(fault, on="reattempt", **detail)
            assert world.book(cid).state == "succeeded"
            assert len(world.tms.bookings(awb)) == 1
            assert world.row("tms_write", awb=awb)["proof"] == "same_key_replay"
    finally:
        server.shutdown()
        server.server_close()
