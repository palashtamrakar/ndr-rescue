"""One test for each row of the table in docs/system-design.md, section 8, and every state against every request."""

from dataclasses import replace
from datetime import date, datetime
from uuid import uuid4

import pytest

from chat import engine, questions
from chat.engine import CheckPincode, Commit, Heard, PincodeChecked, Started, View, Written, decide
from core import dates
from core.clock import IST
from core.types import ACTS, DESK_REASONS, PHASES, PincodeResult, Question, QuestionOption, WriteResult
from fakes.reader import reading

NOW = datetime(2026, 12, 23, 10, 0, tzinfo=IST)  # a Wednesday
THU, FRI, SAT = date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26)
EVENING = {"date": "2026-12-24", "slot": "evening"}
HOME = {"line1": "14 Example Street", "landmark": "water tank", "pincode": "560038"}
OFFER = questions.offer(NOW, dates.SLOT_STARTS)
OPEN = ("NEW", "AWAITING_CUSTOMER", "COLLECTING", "AWAITING_CONFIRMATION", "SLOT_OFFERED", "CLOSED_POLITELY")
OPEN_AT_DESK = ("no_reply", "unclear", "fixed_no_slot")


def view(phase="AWAITING_CUSTOMER", **kw) -> View:
    return View(phase=phase, now=NOW, **{"question": OFFER, **kw})


def confirming(op="reattempt", payload=None, **kw) -> View:
    pid = uuid4()
    payload = payload or {"reattempt": EVENING, "address": HOME, "payment_mode": {"mode": "prepaid"}}.get(
        op, {"reason": "not_ordered"}
    )
    q = Question("confirm", proposal_id=pid)
    if op == "reattempt":
        q = replace(q, date=date.fromisoformat(payload["date"]), slot=payload["slot"])
    proposal = {"id": pid, "op": op, "payload": payload, "readback_seq": 5}
    return view("AWAITING_CONFIRMATION", **{"question": q, "proposal": proposal, **kw})


def open_views() -> list[View]:
    at_desk = [view("NEEDS_DESK", desk_reason=r) for r in OPEN_AT_DESK]
    return [confirming() if p == "AWAITING_CONFIRMATION" else view(p) for p in OPEN] + at_desk


def hear(v: View, r=None, seq=6, not_ordered=False, **kw):
    acts = kw.pop("acts", None)
    return decide(v, Heard(r or reading(acts=acts, **kw), seq, NOW.date(), not_ordered))


def keys(d) -> list[str]:
    return [s.key for s in d.say]


def same(v: View) -> str:
    return "AWAITING_CUSTOMER" if v.phase == "NEW" else v.phase


each_open = pytest.mark.parametrize("v", open_views(), ids=lambda v: f"{v.phase}-{v.desk_reason}")
SLOT = dict(acts=["request_slot"], day="TOMORROW", slot="evening")


# ---- The rows, in order
@pytest.mark.parametrize("act", ACTS)
def test_row_1_writing_says_still_being_confirmed(act):
    if act != "opt_out":
        d = hear(view("WRITING", question=None), acts=[act])
        said = ["still_writing", "desk_human"] if act == "ask_human" else ["still_writing"]
        assert (d.phase, keys(d), d.action, d.propose) == ("WRITING", said, None, None)
        assert ("wants_person" in d.draft) == (act == "ask_human")


@pytest.mark.parametrize("reason", sorted(set(DESK_REASONS) - set(OPEN_AT_DESK) - set(engine.STILL_HELPS)))
def test_row_2_desk_gets_one_holding_line_then_silence(reason):
    first = hear(view("NEEDS_DESK", desk_reason=reason), **SLOT)
    assert (first.phase, keys(first), first.propose) == ("NEEDS_DESK", ["holding"], None)
    then = hear(view("NEEDS_DESK", desk_reason=reason, held=True), **SLOT)
    assert (then.phase, keys(then), then.propose) == ("NEEDS_DESK", [], None)


@pytest.mark.parametrize("reason", engine.STILL_HELPS)
def test_row_2_after_a_refused_change_a_clear_new_request_goes_on(reason):
    v = view("NEEDS_DESK", desk_reason=reason, question=None, held=True)
    d = hear(v, **SLOT)
    assert (d.phase, d.propose, keys(d)) == (
        "AWAITING_CONFIRMATION",
        ("reattempt", EVENING),
        ["readback_slot"],
    )
    for r in (reading("unsure"), reading(acts=["confirm"]), reading(acts=["delivery_question"])):
        assert keys(hear(v, r)) == [] and keys(hear(replace(v, held=False), r)) == ["holding"]
    booked = replace(v, recorded={"op": "reattempt", "date": THU, "slot": "evening"})
    assert hear(booked, **SLOT).propose is None  # something is booked: only a person may change it


def test_row_2_nothing_new_starts_after_an_unconfirmed_write_or_a_possible_stop():
    assert not {"write_unknown", "stop_check"} & {*engine.STILL_HELPS, *engine.BOT_MAY_RESUME}
    assert "asked_human" not in engine.BOT_MAY_RESUME  # only a clear request gets an answer


BOOKED = dict(recorded={"op": "reattempt", "date": THU, "slot": "evening"}, question=None)
RETURNING = dict(recorded={"op": "rto"}, question=None)


@pytest.mark.parametrize(
    ("v", "r", "desk"),
    [
        (
            view("BOOKED", **BOOKED),
            reading(acts=["request_slot"], day="TOMORROW", slot="morning"),
            "change_after_booking",
        ),
        (view("BOOKED", **BOOKED), reading(acts=["request_slot"], day="FRI"), "change_after_booking"),
        (view("BOOKED", **BOOKED), reading(acts=["refuse_delivery"]), "change_after_booking"),
        (view("BOOKED", **BOOKED), reading(acts=["fix_address"]), "change_after_booking"),
        (view("BOOKED", **BOOKED), reading(acts=["ask_human"]), "asked_human"),
        (view("RETURNING", **RETURNING), reading(**SLOT), "change_after_booking"),
        (view("RETURNING", **RETURNING), reading(acts=["ask_human"]), "asked_human"),
    ],
)
def test_row_3_a_change_after_booking_goes_to_the_desk(v, r, desk):
    d = hear(v, r)
    assert (d.phase, d.desk, d.propose, d.action) == ("NEEDS_DESK", desk, None, None)
    assert keys(d)[0] in ("recorded_booked", "recorded_return")  # says what is recorded now


@pytest.mark.parametrize(
    "r",
    [
        reading(acts=["confirm"]), reading(acts=["deny"]), reading("unsure"), reading(acts=["off_topic"]),
        reading(acts=["ask_concession"]), reading(acts=["delivery_question"]), reading(**SLOT),
        reading(acts=["request_slot"]),
    ],
)  # fmt: skip
def test_row_4_after_booking_the_result_is_repeated(r):
    d = hear(view("BOOKED", **BOOKED), r)
    assert (d.phase, keys(d)[0], d.desk, d.propose) == ("BOOKED", "recorded_booked", None, None)


@pytest.mark.parametrize("act", ["confirm", "delivery_question", "refuse_delivery"])
def test_row_4_after_a_return_only_small_talk_gets_the_result_again(act):
    d = hear(view("RETURNING", **RETURNING), acts=[act])
    assert (d.phase, keys(d), d.desk, d.propose) == ("RETURNING", ["recorded_return"], None, None)


@pytest.mark.parametrize("r", [reading("unsure"), reading(acts=["deny"]), reading(acts=["ask_concession"]), reading(acts=["off_topic"])])
def test_row_4_after_a_return_anything_else_may_be_a_protest(r):
    d = hear(view("RETURNING", **RETURNING), r)
    assert (d.phase, keys(d), d.desk) == ("NEEDS_DESK", ["desk_change"], "change_after_booking")


def test_row_4_abuse_after_booking_ends_politely():
    d = hear(view("BOOKED", **BOOKED), acts=["abuse"])
    assert (d.phase, keys(d)) == ("BOOKED", ["closed_politely"])


@each_open
def test_row_5_abuse_ends_politely(v):
    d = hear(v, acts=["abuse"])
    assert (d.phase, keys(d), d.question, d.propose) == ("CLOSED_POLITELY", ["closed_politely"], None, None)


@each_open
def test_row_6_asking_for_a_person(v):
    d = hear(v, acts=["ask_human"])
    assert (d.phase, d.desk, keys(d), d.question) == ("NEEDS_DESK", "asked_human", ["desk_human"], None)


@each_open
def test_row_7_no_concession_but_a_new_slot_or_a_return(v):
    d = hear(v, acts=["ask_concession"])
    assert (d.phase, keys(d)[0], d.propose) == (same(v), "no_concession", None)
    if v.phase == "AWAITING_CONFIRMATION":
        assert d.question == v.question
    else:
        assert [o.act for o in d.question.options] == ["request_slot", "request_slot", "refuse_delivery"]


@each_open
@pytest.mark.parametrize("act", ["off_topic", "delivery_question"])
def test_rows_8_and_9_answer_and_repeat_the_open_question(v, act):
    d = hear(v, acts=[act])
    first = {"off_topic": "off_topic", "delivery_question": "status_waiting"}[act]
    assert (d.phase, keys(d)[0], d.question, d.propose) == (same(v), first, v.question, None)
    assert keys(d)[-1] in ("ask_slot", "readback_slot")


def test_rows_8_and_9_offer_a_menu_when_nothing_was_asked():
    d = hear(view("CLOSED_POLITELY", question=None), acts=["off_topic"])
    assert [o.act for o in d.question.options][2:] == ["fix_address", "pay_online", "refuse_delivery"]


def test_row_9_tells_what_is_due_and_never_says_paid():
    assert "status_cash" in keys(hear(view(), acts=["delivery_question"]))
    d = hear(view(cod=False, link_sent=True, link="https://pay.example/1"), acts=["delivery_question"])
    assert "status_link" in keys(d) and "status_cash" not in keys(d)


def test_row_10_a_valid_yes_commits():
    v = confirming()
    d = hear(v, acts=["confirm"])
    assert (d.phase, d.action) == ("WRITING", Commit(v.proposal["id"]))


@pytest.mark.parametrize(
    ("v", "r", "seq"),
    [
        (confirming(), reading(acts=["confirm"]), 5),  # sent before the read-back
        (replace(confirming(), proposal=None), reading(acts=["confirm"]), 6),  # no longer open
        (
            replace(confirming(), question=OFFER),
            reading(acts=["confirm"]),
            6,
        ),  # the last question was another one
        (confirming(), reading(acts=["confirm", "delivery_question"]), 6),  # not only a yes
        (confirming(), reading("unsure", ["confirm"]), 6),
        (view(), reading(acts=["confirm"]), 6),
        (view("SLOT_OFFERED"), reading(acts=["confirm"]), 6),
    ],
)
def test_row_10_anything_less_than_a_valid_yes_does_not_write(v, r, seq):
    d = hear(v, r, seq=seq)
    assert d.action is None and d.propose is None


def test_row_10_a_yes_to_a_slot_that_has_passed_offers_new_ones():
    v = confirming(payload={"date": "2026-12-23", "slot": "morning"})
    d = hear(v, acts=["confirm"])
    assert (d.phase, d.action, keys(d)) == ("COLLECTING", None, ["slot_started", "ask_slot"])


@pytest.mark.parametrize(
    ("op", "said", "kind"),
    [
        ("reattempt", ["denied", "ask_slot"], "choice"),
        ("address", ["denied", "ask_change"], "address"),
        ("payment_mode", ["denied", "ask_slot"], "choice"),
        ("rto", ["denied_return", "ask_slot"], "choice"),
    ],
)
def test_row_11_a_no_voids_it_and_asks_what_to_change(op, said, kind):
    d = hear(confirming(op), acts=["deny"])
    assert (d.phase, keys(d), d.question.kind, d.question.proposal_id) == ("COLLECTING", said, kind, None)


def test_row_11_the_refused_slot_is_not_offered_again():
    d = hear(confirming(), acts=["deny"])
    assert (THU, "evening") not in {(o.date, o.slot) for o in d.question.options}


def test_row_12_a_no_after_a_fix_goes_to_the_desk():
    d = hear(view("SLOT_OFFERED"), acts=["deny"])
    assert (d.phase, d.desk, keys(d), d.propose) == ("NEEDS_DESK", "fixed_no_slot", ["desk_no_slot"], None)


@each_open
def test_row_13_a_legal_slot_is_read_back(v):
    d = hear(v, **SLOT)
    assert (d.phase, d.propose, d.action) == ("AWAITING_CONFIRMATION", ("reattempt", EVENING), None)
    assert keys(d) == ["readback_slot"] and d.say[0].params["when"] == (THU, "evening")
    assert (d.question.kind, d.question.date, d.question.slot) == ("confirm", THU, "evening")


def test_row_13_a_picked_number_uses_the_saved_date():
    offered = Question("choice", (QuestionOption("request_slot", FRI, "morning"),))
    d = hear(view(question=offered), acts=["request_slot"], day="TOMORROW", slot="evening", choice=1)
    assert d.propose == ("reattempt", {"date": "2026-12-25", "slot": "morning"})


@pytest.mark.parametrize(
    ("day", "slot", "said", "kind"),
    [
        ("TOMORROW", None, ["ask_time"], "slot"),
        (None, "evening", ["ask_day"], "day"),
        (None, None, ["ask_slot"], "choice"),
        ("UNCLEAR", None, ["ask_slot"], "choice"),
        ("PAST", None, ["ask_slot"], "choice"),
        ("SUN", "morning", ["too_late", "ask_slot"], "choice"),
        ("SUN", None, ["too_late", "ask_slot"], "choice"),
        ("TODAY", "morning", ["slot_started", "ask_slot"], "choice"),
        ("TUE", "morning", ["too_late", "ask_slot"], "choice"),
        ("LATER_THAN_WINDOW", "morning", ["too_late", "ask_slot"], "choice"),
    ],
)
def test_row_14_a_missing_or_illegal_part_is_asked_for(day, slot, said, kind):
    for v in open_views():
        if v.phase != "AWAITING_CONFIRMATION":  # there, the open read-back fills the gap: tested below
            d = hear(v, acts=["request_slot"], day=day, slot=slot)
            assert (d.phase, keys(d), d.question.kind, d.propose) == ("COLLECTING", said, kind, None)
            offered = [o for o in d.question.options if o.date and o.slot]
            assert all(dates.check(o.date, o.slot, NOW) is None for o in offered)


@pytest.mark.parametrize("slot", ["morning", None])
def test_row_14_a_sunday_inside_the_window(slot):
    friday = datetime(2026, 12, 25, 10, 0, tzinfo=IST)
    r = reading(acts=["request_slot"], day="SUN", slot=slot)
    d = decide(replace(view(), now=friday), Heard(r, 6, friday.date()))
    assert (d.phase, keys(d)) == ("COLLECTING", ["sunday", "ask_slot"])
    assert all(o.date is None or o.date.weekday() != 6 for o in d.question.options)


def test_row_14_answers_fill_the_missing_part():
    d = hear(
        view(question=questions.which_time(FRI, NOW, dates.SLOT_STARTS)),
        acts=["request_slot"],
        slot="morning",
    )
    assert d.propose[1] == {"date": "2026-12-25", "slot": "morning"}
    d = hear(
        view(question=questions.which_day("evening", NOW, dates.SLOT_STARTS)),
        acts=["request_slot"],
        day="SAT",
    )
    assert d.propose[1] == {"date": "2026-12-26", "slot": "evening"}
    d = hear(confirming(), acts=["request_slot"], slot="morning")  # "yes, but morning"
    assert (d.propose[1], d.action) == ({"date": "2026-12-24", "slot": "morning"}, None)


def test_row_14_another_time_asks_for_the_day():
    d = hear(view(), acts=["request_slot"], choice=3)
    assert (d.phase, keys(d), d.question.kind) == ("COLLECTING", ["ask_which_day"], "day")
    want_or_return = Question("choice", (questions.ANOTHER_TIME, QuestionOption("refuse_delivery")))
    assert keys(hear(view(question=want_or_return), acts=["request_slot"], choice=1)) == ["ask_slot"]


def address(**kw):
    return {"line1": None, "landmark": None, "pincode": None, "rejected": None, "problem": None, **kw}


@each_open
def test_row_15_a_complete_address_is_checked_then_read_back(v):
    d = hear(v, acts=["fix_address"], address=address(**HOME))
    assert d.action == CheckPincode("560038") and not d.say
    d = decide(replace(v, draft=d.draft), PincodeChecked(PincodeResult(True, True)))
    assert (d.phase, d.propose, keys(d)) == ("AWAITING_CONFIRMATION", ("address", HOME), ["readback_address"])


@each_open
def test_row_16_only_the_missing_part_is_asked_for(v):
    d = hear(v, acts=["fix_address"], address=address(line1="14 Example Street", pincode="560038"))
    assert (d.phase, d.question.missing, d.propose) == ("COLLECTING", ("landmark",), None)
    assert d.draft["address"] == {"line1": "14 Example Street", "pincode": "560038"}
    d = hear(replace(v, draft=d.draft), acts=["fix_address"], address=address(landmark="water tank"))
    assert d.action == CheckPincode("560038") and d.draft["address"] == HOME


def test_row_16_an_address_in_parts_is_not_dropped():
    v = view("COLLECTING", question=Question("address", missing=("landmark", "pincode")),
             draft={"address": {"line1": "12 MG Road"}})  # fmt: skip
    d = hear(v, reading("unsure"))
    assert (keys(d), d.question) == (["not_understood", "ask_address"], v.question)
    assert d.draft["address"] == v.draft["address"]
    d = hear(v, acts=["deny"], why="part_unknown")
    assert keys(d) == ["address_needed", "landmark_help", "ask_address"] and d.question == v.question
    again = hear(replace(v, unsure_count=d.unsure_count), acts=["deny"], why="part_unknown")
    assert (again.phase, again.desk, again.draft["address"]) == ("NEEDS_DESK", "unclear", v.draft["address"])


@pytest.mark.parametrize(
    ("before", "said", "after"),
    [("12 MG Road", "14", "14 MG Road"), ("Flat 3B, Lake View", "4", "Flat 4, Lake View"), ("12 MG Road", "9 Hill Street", "9 Hill Street")],
)  # fmt: skip
def test_row_16_a_new_house_number_keeps_the_street(before, said, after):
    v = view(draft={"address": {**HOME, "line1": before}})
    assert hear(v, acts=["fix_address"], address=address(line1=said)).draft["address"]["line1"] == after


@pytest.mark.parametrize(
    ("result", "said"),
    [
        (PincodeResult(False, False), "pincode_unknown"),
        (PincodeResult(True, False), "pincode_not_served"),
        (None, "pincode_unchecked"),
    ],
)
def test_row_16_a_refused_pincode_is_asked_again_and_the_rest_is_kept(result, said):
    d = decide(view(draft={"address": HOME}), PincodeChecked(result))
    assert (d.phase, keys(d), d.question.missing) == ("COLLECTING", [said, "ask_address"], ("pincode",))
    assert (
        d.draft["address"] == {"line1": "14 Example Street", "landmark": "water tank"} and d.propose is None
    )


def test_row_16_an_unchecked_pincode_is_tried_again_on_the_next_message():
    d = decide(view(draft={"address": HOME}), PincodeChecked(None))
    v = replace(view(), phase=d.phase, draft=d.draft, question=d.question)
    for acts in (["confirm"], []):
        again = hear(v, acts=acts)
        assert again.action == CheckPincode("560038") and again.draft["address"] == HOME
        assert "unchecked" not in again.draft
    other = hear(v, acts=["fix_address"], address=address(pincode="560001"))
    assert other.action == CheckPincode("560001") and "unchecked" not in other.draft
    slot = hear(v, acts=["request_slot"], day="TOMORROW", slot="evening")  # kept until the address is saved
    assert slot.action == CheckPincode("560038") and slot.draft["address"] == HOME
    assert (slot.draft["date"], slot.draft["slot"]) == ("2026-12-24", "evening")


def test_row_16_a_short_pincode_is_never_padded():
    d = hear(view(), acts=["fix_address"], address=address(line1="14 X", landmark="tank", rejected="56003"))
    assert (keys(d), d.question.missing, d.action) == (["pincode_digits", "ask_address"], ("pincode",), None)


@each_open
def test_row_17_paying_online(v):
    d = hear(v, acts=["pay_online"])
    assert (d.phase, d.propose, keys(d)) == (
        "AWAITING_CONFIRMATION", ("payment_mode", {"mode": "prepaid"}), ["readback_payment"],
    )  # fmt: skip
    sent = hear(replace(v, cod=False, link_sent=True, link="https://pay.example/1"), acts=["pay_online"])
    assert (sent.propose, keys(sent)[0]) == (None, "status_link")


@each_open
def test_row_18_a_return_shows_the_parcel_once(v):
    d = hear(v, acts=["refuse_delivery"], not_ordered=True)
    assert (d.phase, d.propose, keys(d)) == (
        "AWAITING_CONFIRMATION", ("rto", {"reason": "not_ordered"}), ["readback_return"],
    )  # fmt: skip
    again = hear(replace(v, draft=d.draft), acts=["refuse_delivery"])
    assert (again.propose[1], keys(again)) == ({"reason": "not_ordered"}, ["readback_return_again"])
    plain = hear(v, acts=["refuse_delivery"])
    assert plain.propose[1] == {"reason": "customer_refused"}


@each_open
@pytest.mark.parametrize("r", [reading("unsure"), reading(acts=["confirm"]), reading(acts=["deny"])])
def test_row_19_a_numbered_question_twice_then_the_desk(v, r):
    if (
        v.phase == "AWAITING_CONFIRMATION"
        and r["acts"]
        or v.phase == "SLOT_OFFERED"
        and r["acts"] == ["deny"]
    ):
        return  # rows 10 to 12
    d = hear(v, r)
    assert (d.phase, keys(d)[0], d.unsure_count, d.taken) == (same(v), "not_understood", 1, "asked_again")
    assert d.propose is None and d.action is None
    if v.phase == "AWAITING_CONFIRMATION":  # only Yes and No: a "1" could be meant for an older list
        assert d.question == v.question and keys(d)[-1] == "readback_slot"
    else:
        assert d.question.options and engine.PERSON not in d.question.options
    second = hear(replace(v, unsure_count=1, question=d.question), r)
    assert (second.phase, second.desk, second.unsure_count) == (same(v), None, 2)
    assert second.question.options[-1] == engine.PERSON  # and a person is offered
    then = hear(replace(v, unsure_count=2, question=second.question), r)
    if v.desk_reason == "unclear":
        assert (then.phase, then.desk, keys(then)) == ("NEEDS_DESK", None, ["holding"])
    else:
        assert (then.phase, then.desk, keys(then)) == ("NEEDS_DESK", "unclear", ["desk_unclear"])
    assert then.question is None if v.phase == "AWAITING_CONFIRMATION" else then.question.options  # still open


def test_row_19_nonsense_at_the_desk_is_not_answered_for_ever():
    v = view("NEEDS_DESK", desk_reason="unclear", unsure_count=3)
    first = hear(v, reading("unsure"))
    assert keys(first) == ["holding"] and first.unsure_count > 2
    assert keys(hear(replace(v, held=True), reading("unsure"))) == []


def test_row_19_a_number_that_is_not_in_the_list():
    d = hear(view(), reading("unsure", why="bad_option_number"))
    assert d.say[0] == engine.S("bad_number", count=3) and d.question == OFFER and d.unsure_count == 1


def test_row_8_hello_thanks_and_a_complaint_get_a_line_of_their_own():
    for why, key in (("greeting", "hello"), ("thanks", "welcome"), ("trouble", "sorry_trouble")):
        assert keys(hear(view(), acts=["off_topic"], why=why)) == [key, "ask_slot"]
        assert keys(hear(view("BOOKED", **BOOKED), acts=["off_topic"], why=why)) == [key, "recorded_booked"]


def test_any_time_reads_back_the_first_free_slot():
    any_time = dict(acts=["request_slot"], why="any_time")
    first = {"date": "2026-12-24", "slot": "morning"}
    assert hear(view(), **any_time).propose == ("reattempt", first)
    assert hear(view(), **any_time, day="FRI").propose[1] == {"date": "2026-12-25", "slot": "morning"}
    assert hear(view(), **any_time, slot="evening").propose[1] == EVENING
    assert hear(view(), **any_time, day="TODAY").propose[1] == {"date": "2026-12-23", "slot": "afternoon"}
    assert keys(hear(view(), **any_time, day="SUN")) == ["too_late", "ask_slot"]


def test_any_clear_answer_resets_the_count():
    assert hear(view(unsure_count=1), **SLOT).unsure_count == 0


def test_maybe_adds_choices_and_is_never_acted_on():
    d = hear(view(), reading("unsure", maybe=["refuse_delivery", "ask_human", "delivery_question"]))
    assert [o.act for o in d.question.options][-2:] == ["refuse_delivery", "ask_human"] and d.propose is None
    d = hear(confirming(), reading("unsure", maybe=["fix_address"]))
    assert not d.question.options and d.question.proposal_id  # a read-back never gets a list


# ---- The rules under the table
def test_several_requests_take_the_first_and_keep_the_slot():
    r = reading(acts=["fix_address", "request_slot"], day="TOMORROW", slot="evening", address=address(**HOME))
    v = view()
    d = hear(v, r)
    d = decide(replace(v, draft=d.draft), PincodeChecked(PincodeResult(True, True)))
    assert d.propose[0] == "address"
    d = decide(view("SLOT_OFFERED", draft=d.draft), Written("address", HOME, WriteResult("succeeded")))
    assert (d.phase, d.propose) == ("AWAITING_CONFIRMATION", ("reattempt", EVENING))
    assert keys(d) == ["done_address", "not_booked_yet", "readback_slot"]


def test_address_then_payment_then_slot():
    r = reading(acts=["fix_address", "pay_online", "request_slot"], day="TOMORROW", slot="evening",
                address=address(**HOME))  # fmt: skip
    draft = hear(view(), r).draft
    d = decide(view("SLOT_OFFERED", draft=draft), Written("address", HOME, WriteResult("succeeded")))
    assert d.propose == ("payment_mode", {"mode": "prepaid"})
    paid = WriteResult("succeeded", payment_link="https://pay.example/1")
    d = decide(view("SLOT_OFFERED", draft=d.draft), Written("payment_mode", {"mode": "prepaid"}, paid))
    assert (d.propose, keys(d)) == (
        ("reattempt", EVENING),
        ["done_payment", "not_booked_yet", "readback_slot"],
    )


@pytest.mark.parametrize("op", ["address", "payment_mode"])
def test_a_slot_asked_for_during_another_read_back_waits_its_turn(op):
    v = confirming(op)
    d = hear(v, **SLOT)
    assert (d.phase, d.question, d.propose) == ("AWAITING_CONFIRMATION", v.question, None)
    assert (d.draft["date"], d.draft["slot"]) == ("2026-12-24", "evening")


def test_an_open_slot_is_kept_while_the_address_is_fixed():
    d = hear(confirming(), acts=["fix_address"], address=address(line1="14 Example Street"))
    assert (d.phase, d.draft["date"], d.draft["slot"]) == ("COLLECTING", "2026-12-24", "evening")


@pytest.mark.parametrize("act", engine.REQUESTS)
def test_an_action_the_brand_does_not_allow_goes_to_the_desk(act):
    d = hear(view(allowed=()), acts=[act], day="TOMORROW", slot="evening")
    assert (d.phase, d.desk, d.propose) == ("NEEDS_DESK", "action_not_allowed", None)


def test_choices_leave_out_what_the_brand_does_not_allow():
    v = view("CLOSED_POLITELY", question=None, allowed=("reattempt", "address"))
    d = hear(v, reading("unsure", maybe=["refuse_delivery"]))
    assert {o.act for o in d.question.options} == {"request_slot", "fix_address"}


@each_open
def test_a_stop_hint_gets_one_reply_then_silence(v):
    d = hear(v, acts=["abuse"], stop_hint=True)
    assert (d.phase, keys(d), d.desk, d.stop_check) == ("NEEDS_DESK", ["closed_politely"], "stop_check", True)
    d = hear(v, reading(**SLOT, stop_hint=True))
    assert (keys(d), d.question, d.propose, d.stop_check) == (["desk_human"], None, None, True)
    d = hear(v, acts=["confirm"], stop_hint=True)
    assert d.action is None and d.stop_check


def test_ask_only_acts_on_picked_numbers_only():
    v = view(ask_only=True)
    assert hear(v, **SLOT).propose is None
    d = hear(v, acts=["request_slot"], choice=1)
    assert d.propose == ("reattempt", EVENING) and [o.act for o in d.question.options] == ["confirm", "deny"]
    pending = replace(confirming(), ask_only=True, question=replace(d.question, proposal_id=(p := uuid4())))
    pending = replace(pending, proposal={**pending.proposal, "id": p})
    assert hear(pending, acts=["confirm"]).action is None
    assert hear(pending, acts=["confirm"], choice=1).action == Commit(p)
    assert hear(v, acts=["fix_address"], choice=1).desk == "asked_human"
    d = hear(v, acts=["request_slot"], choice=3)  # another time
    assert d.question.kind == "choice" and len(d.question.options) == 6


# ---- The first message
@pytest.mark.parametrize(
    ("reason", "said", "acts"),
    [
        ("CUSTOMER_NOT_REACHABLE", "ask_slot", ["request_slot"] * 3),
        ("FUTURE_DELIVERY_REQUESTED", "ask_slot", ["request_slot"] * 3),
        ("COD_NOT_READY", "ask_pay_or_slot", ["pay_online", "request_slot", "request_slot"]),
        ("CUSTOMER_REFUSED", "ask_want_or_return", ["request_slot", "refuse_delivery"]),
        ("ADDRESS_ISSUE", "ask_address", []),
        ("SOMETHING_NEW", "ask_slot", ["request_slot"] * 3),
    ],
)
def test_openers(reason, said, acts):
    d = decide(view("NEW", question=None, reason_code=reason), Started())
    assert (d.phase, keys(d)[0], keys(d)[2:]) == ("AWAITING_CUSTOMER", "opener", ["safety", said])
    assert [o.act for o in d.question.options] == acts


def test_opener_does_not_offer_what_is_not_possible():
    d = decide(view("NEW", question=None, reason_code="COD_NOT_READY", cod=False, link_sent=True), Started())
    assert {o.act for o in d.question.options} == {"request_slot"}
    d = decide(view("NEW", question=None, reason_code="CUSTOMER_REFUSED", allowed=("reattempt",)), Started())
    assert {o.act for o in d.question.options} == {"request_slot"}


# ---- After the write
@pytest.mark.parametrize("op", ["address", "payment_mode"])
def test_after_a_fix_delivery_is_not_booked_yet_and_the_question_is_not_yes_or_no(op):
    d = decide(view("SLOT_OFFERED", draft={"address": HOME}), Written(op, HOME, WriteResult("succeeded")))
    assert (d.phase, keys(d)[1:]) == ("SLOT_OFFERED", ["not_booked_yet", "ask_slot"])
    assert d.question.kind == "choice" and d.draft == {"fixed": True}


@pytest.mark.parametrize(("cod", "tip"), [(True, "tip_cash"), (False, "tip_phone")])
def test_after_a_booking_one_tip(cod, tip):
    d = decide(view("BOOKED", cod=cod), Written("reattempt", EVENING, WriteResult("succeeded")))
    assert (d.phase, keys(d), d.question) == ("BOOKED", ["done_slot", tip, "closing"], None)


def test_after_a_return():
    d = decide(view("RETURNING"), Written("rto", {"reason": "not_ordered"}, WriteResult("succeeded")))
    assert (d.phase, keys(d)) == ("RETURNING", ["done_return", "closing"])


@pytest.mark.parametrize("op", ["reattempt", "address", "payment_mode", "rto"])
@pytest.mark.parametrize(
    ("state", "code", "phase", "said"),
    [
        ("unknown", None, "WRITING", "not_confirmed_yet"),
        ("unknown", "mismatch", "NEEDS_DESK", "desk_unconfirmed"),
        ("rejected", "SOMETHING", "NEEDS_DESK", "desk_rejected"),
        ("rejected", None, "NEEDS_DESK", "desk_rejected"),
        ("refused", "ndr_closed", "NEEDS_DESK", "desk_rejected"),
    ],
)
def test_only_succeeded_gives_a_success_message(op, state, code, phase, said):
    payload = {"reattempt": EVENING, "address": HOME}.get(op, {})
    d = decide(view("WRITING", question=None), Written(op, payload, WriteResult(state, code)))
    assert (d.phase, keys(d)) == (phase, [said])


def test_recovery_that_gave_up_goes_to_the_desk():
    v = view("NEEDS_DESK", desk_reason="write_unknown", question=None)
    d = decide(v, Written("reattempt", EVENING, WriteResult("unknown")))
    assert (d.phase, keys(d)) == ("NEEDS_DESK", ["desk_unconfirmed"])


def test_opted_out_in_the_tms_goes_silent():
    d = decide(view("WRITING"), Written("reattempt", EVENING, WriteResult("rejected", "OPTED_OUT")))
    assert (keys(d), d.opted_out) == ([], True)


@pytest.mark.parametrize("state", ["rejected", "refused"])
@pytest.mark.parametrize(
    ("code", "said"), [("BAD_PINCODE", "pincode_unknown"), ("NOT_SERVICEABLE", "pincode_not_served")]
)
def test_a_pincode_the_tms_refuses_is_asked_again(state, code, said):
    d = decide(view("COLLECTING", question=None), Written("address", HOME, WriteResult(state, code)))
    assert (d.phase, keys(d), d.question.missing) == ("COLLECTING", [said, "ask_address"], ("pincode",))


@pytest.mark.parametrize("code", ["past", "too_late", "sunday", "slot_started", "bad_slot"])
def test_a_refused_slot_is_explained_and_legal_ones_offered(code):
    d = decide(confirming(), Written("reattempt", EVENING, WriteResult("refused", code)))
    assert (d.phase, keys(d), d.question.kind) == ("COLLECTING", [code, "ask_slot"], "choice")


def test_a_refused_write_after_a_stop_says_nothing():
    assert decide(confirming(), Written("reattempt", EVENING, WriteResult("refused", "cancelled"))).say == ()


# ---- Every state against every request
@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("act", [*ACTS, None])
def test_every_state_and_request_has_an_outcome(phase, act):
    for reason in DESK_REASONS if phase == "NEEDS_DESK" else [None]:
        v = confirming() if phase == "AWAITING_CONFIRMATION" else view(phase, desk_reason=reason)
        for day, slot in ((None, None), ("TOMORROW", "evening"), ("SUN", None), ("LATER_THAN_WINDOW", None)):
            for unsure in (0, 1, 2):
                r = reading("ok" if act else "unsure", [act] if act else [], day=day, slot=slot)
                d = hear(replace(v, unsure_count=unsure), r)
                assert d.phase in PHASES and (d.desk is None or d.desk in DESK_REASONS)
                assert d.say or d.action or d.taken in ("none", "paused")
                assert not isinstance(d.action, Commit) or (phase, act) == (
                    "AWAITING_CONFIRMATION",
                    "confirm",
                )
                if d.phase == "NEEDS_DESK" and phase != "NEEDS_DESK":
                    assert d.desk
                if phase == "OPTED_OUT":
                    assert not d.say
                if d.question and d.question.kind == "confirm":
                    assert d.propose or d.question.proposal_id


@pytest.mark.parametrize("v", [view(), view("COLLECTING"), view("SLOT_OFFERED"), confirming()], ids=lambda v: v.phase)
def test_an_unconfirmed_change_needs_a_person_before_anything_new(v):
    """The bot can only read back something that the courier part would refuse."""
    for r in (reading(**SLOT), reading(acts=["confirm"]), reading(acts=["refuse_delivery"])):
        d = hear(replace(v, stuck=True), r)
        assert (d.phase, d.desk, keys(d), d.action, d.propose) == (
            "NEEDS_DESK", "write_unknown", ["desk_unconfirmed"], None, None,
        )  # fmt: skip
