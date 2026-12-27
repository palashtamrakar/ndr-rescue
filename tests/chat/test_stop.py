"""STOP, "maybe STOP", the pop-up while a person runs the chat, and hand-back."""

import pytest

from chat.templates import FILES
from core import messages
from core.types import WriteResult
from fakes.reader import reading

ME = "human:Fatima"


def human_says(c, text="Hello, this is the delivery team."):
    with c.ctx.db.tx() as conn:
        return messages.send(conn, c.cid, text, c.ctx.clock.now(), sender=ME)


# ---- STOP while the bot runs the chat
def test_stop_is_confirmed_once_then_nothing_ever(chat):
    c = chat()
    c.say("tomorrow evening")
    r = c.say("stop")
    assert (r.phase, r.action_taken) == ("OPTED_OUT", "opted_out") and len(r.messages) == 1
    assert c.writes() == [("opt_out", {})]
    n = len(c.sent())
    for text in ("stop", "yes", "hello?", "1"):
        assert c.say(text).messages == []
    assert c.wait(days=3) == 1 and len(c.sent()) == n  # one backup job, which finds the TMS already knows
    assert c.writes() == [("opt_out", {})]
    assert (
        len(c.rows("SELECT 1 FROM message_reading WHERE conversation_id = %s")) == 2
    )  # nothing is read any more


@pytest.mark.parametrize("lang", FILES)
def test_the_confirmation_is_in_the_chats_language(chat, ctx, lang):
    c = chat()
    ctx.reader.script["x"] = reading("stop", ["opt_out"], language=lang)
    assert c.text("x") == FILES[lang].TEXT["opt_out_done"]


@pytest.mark.parametrize(
    "before", [["tomorrow evening", "yes"], ["you are useless idiots"], ["talk to a person"], []]
)
def test_stop_works_in_every_state(chat, before):
    c = chat()
    if before:
        c.say(*before)
    assert c.say("stop").phase == "OPTED_OUT" and len(c.writes("opt_out")) == 1


def test_stop_during_a_write(chat, ctx):
    """The write is already on its way, so it is only settled. The customer gets the STOP line and nothing else."""
    c = chat()
    c.say("tomorrow evening")
    settle, seen = ctx.courier._settle, []

    def slow(*args):
        if not seen:
            seen.append(1)
            seen.append(c.say("stop"))
        return settle(*args)

    ctx.courier._settle = slow
    r = c.say("yes")
    assert r.messages == [] and seen[1].phase == "OPTED_OUT" and len(seen[1].messages) == 1
    assert (c.row["phase"], c.row["outcome"], len(c.writes("reattempt"))) == ("OPTED_OUT", "booked", 1)
    assert c.sent()[-1]["template_id"] == "opt_out_done"


def test_stop_while_a_write_is_unknown(chat, ctx):
    c = chat()
    ctx.courier.next_results = [WriteResult("unknown")]
    c.say("tomorrow evening", "yes", "stop")
    n = len(c.sent())
    ctx.courier.settle(
        c.rows("SELECT id FROM tms_write WHERE conversation_id = %s AND op = 'reattempt'")[0]["id"]
    )
    assert len(c.sent()) == n and c.row["phase"] == "OPTED_OUT"


def test_stop_that_the_tms_does_not_answer_still_silences_the_chat(chat, ctx):
    c = chat()
    ctx.courier.next_results = [WriteResult("unknown")]
    assert len(c.say("stop").messages) == 1 and c.row["suppressed"] and c.say("hi").messages == []


# ---- Maybe STOP
def test_maybe_stop_is_silent_and_goes_to_the_desk(chat):
    c = chat()
    c.say("tomorrow evening")
    r = c.say("stop it")
    assert (r.messages, r.phase, r.action_taken) == ([], "NEEDS_DESK", "paused")
    assert (c.row["stop_check"], c.row["desk_reason"], c.row["open_question"]) == (True, "stop_check", None)
    assert c.say("yes").messages == [] and c.say("hello?").messages == [] and c.writes() == []
    assert c.wait(days=1) == 0 and "stop_check" in c.events()
    assert len(c.say("stop").messages) == 1  # a clear STOP is still obeyed


def test_abuse_with_a_hint_of_stop_gets_one_reply_then_silence(chat):
    c = chat()
    r = c.say("stop wasting my time")
    assert "sorry for the trouble" in r.messages[0].text and c.row["stop_check"]
    assert (c.row["phase"], c.row["desk_reason"]) == ("NEEDS_DESK", "stop_check") and c.say(
        "hello?"
    ).messages == []


def test_a_maybe_stop_during_a_write_is_not_lost(chat, ctx):
    c = chat()
    c.say("tomorrow evening")
    settle = ctx.courier._settle

    def slow(*args):
        c.say("stop it")
        return settle(*args)

    ctx.courier._settle = slow
    assert c.say("yes").messages == []
    assert (c.row["phase"], c.row["desk_reason"], c.row["outcome"]) == ("NEEDS_DESK", "stop_check", "booked")
    assert len(c.rows("SELECT 1 FROM handoff WHERE conversation_id = %s AND closed_at IS NULL")) == 1


# ---- While a person runs the chat
def test_the_bot_is_silent_while_a_person_runs_the_chat(chat):
    c = chat()
    c.take()
    assert c.say("tomorrow evening").messages == [] and c.say("yes").messages == [] and c.writes() == []
    assert c.wait(days=1) == 0 and len(c.sent()) == 1
    assert c.ctx.reader.calls[-1][1] is None  # they answer the person, not our old question


@pytest.mark.usefixtures("overrides_on")
def test_stop_with_no_click_opts_out_after_ten_seconds(chat):
    c = chat()
    c.take()
    r = c.say("stop")
    assert r.messages == [] and c.row["stop_requested_at"] and not c.row["suppressed"]
    assert human_says(c) is None and c.wait(seconds=9) == 0 and not c.row["suppressed"]
    # the pop-up, and the call to the courier as a job of its own, so that a slow courier delays no other pop-up
    assert c.wait(seconds=1) == 2 and c.row["phase"] == "OPTED_OUT" and c.writes() == [("opt_out", {})]
    assert c.sent()[-1]["template_id"] == "opt_out_done" and human_says(c) is None
    assert c.rows("SELECT 1 FROM stop_override WHERE conversation_id = %s") == []


@pytest.mark.usefixtures("overrides_on")
def test_an_override_lets_only_that_person_write_and_adds_one_report_row(chat, ctx):
    c = chat()
    c.take()
    c.say("stop")
    assert not ctx.chat.override_stop(c.cid, "human:Someone") and ctx.chat.override_stop(c.cid, ME)
    assert not ctx.chat.override_stop(c.cid, ME)
    assert c.wait(minutes=5) == 0 and not c.row["suppressed"] and human_says(c)
    with ctx.db.tx() as conn:
        assert messages.send(conn, c.cid, "x", ctx.clock.now()) is None  # not the bot
        assert messages.send(conn, c.cid, "x", ctx.clock.now(), sender="human:Someone") is None
    rows = c.rows("SELECT * FROM stop_override WHERE conversation_id = %s")
    assert len(rows) == 1 and rows[0]["operator"] == ME
    c.say("stop")  # a second STOP opens the pop-up again
    assert c.row["stop_requested_at"] and human_says(c) is None
    assert ctx.chat.override_stop(c.cid, ME)
    assert len(c.rows("SELECT 1 FROM stop_override WHERE conversation_id = %s")) == 2


@pytest.mark.usefixtures("overrides_on")
def test_a_click_just_before_the_timer_wins(chat, ctx):
    from chat import stop

    c = chat()
    c.take()
    c.say("stop")
    ctx.clock.advance(seconds=10)
    assert ctx.chat.override_stop(c.cid, ME)
    assert (
        stop.opt_out(ctx.chat, c.cid, "timer", only_if_asked=True).messages == [] and not c.row["suppressed"]
    )


@pytest.mark.usefixtures("overrides_on")
def test_an_operator_can_opt_the_customer_out(chat, ctx):
    c = chat()
    c.take()
    c.say("stop")
    r = ctx.chat.opt_out(c.cid, ME)
    assert (r.phase, len(r.messages)) == ("OPTED_OUT", 1) and ctx.chat.opt_out(c.cid, ME).messages == []
    assert c.wait(minutes=1) == 1 and len(c.writes("opt_out")) == 1  # the backup job adds nothing


@pytest.mark.parametrize("text", ["stop it", "stop wasting my time"])
def test_a_maybe_stop_shows_the_operator_a_banner_with_no_timer(chat, text):
    c = chat()
    c.take()
    assert c.say(text).messages == [] and c.row["stop_check"] and not c.row["stop_requested_at"]
    assert c.wait(minutes=5) == 0 and human_says(c)


# ---- Hand-back
def test_hand_back_sends_a_fresh_list_and_forgets_the_old_yes(chat):
    c = chat()
    c.say("tomorrow evening")
    c.take()
    n = len(c.sent())
    c.hand_back()
    assert len(c.sent()) == n + 1 and c.row["open_question"]["kind"] == "choice"
    assert (c.row["phase"], c.row["current_proposal_id"]) == ("AWAITING_CUSTOMER", None)
    assert c.say("yes").action_taken == "asked_again" and c.writes() == []
    assert c.say("tomorrow evening", "yes").phase == "BOOKED"


def test_hand_back_after_the_operator_booked(chat, ctx):
    c = chat()
    c.take()
    ctx.courier._apply(c.row["awb"], "reattempt", {"date": "2026-12-25", "slot": "morning"}, ctx.clock.now())
    c.hand_back()
    assert c.row["phase"] == "BOOKED" and "Friday 25 December, morning" in c.text("when is it coming?")


def test_hand_back_with_the_courier_down_or_silent_customer(chat, ctx):
    c = chat()
    c.take()
    ctx.courier.down = True
    c.hand_back()
    assert c.row["phase"] == "AWAITING_CUSTOMER"
    ctx.courier.down = False
    # like any other question: the one reminder, then the desk
    assert c.wait(minutes=44) == 0 and c.wait(minutes=1) == 1 and c.row["reminder_sent_at"]
    assert c.wait(minutes=45) == 1 and c.row["desk_reason"] == "no_reply"


@pytest.mark.usefixtures("overrides_on")
def test_hand_back_after_an_override_opts_out(chat, ctx):
    c = chat()
    c.take()
    c.say("stop")
    ctx.chat.override_stop(c.cid, ME)
    n = len(c.sent())
    c.hand_back()
    assert c.row["phase"] == "OPTED_OUT" and len(c.sent()) == n + 1 and c.writes() == [("opt_out", {})]


def test_hand_back_clears_a_maybe_stop(chat):
    c = chat()
    c.say("stop it")
    c.take()
    n = len(c.sent())
    c.hand_back()
    assert len(c.sent()) == n  # after a possible STOP the customer writes first
    assert not c.row["stop_check"] and c.say("tomorrow evening").phase == "AWAITING_CONFIRMATION"


def test_with_overriding_off_a_stop_in_a_persons_chat_is_obeyed_at_once(chat, ctx):
    c = chat()
    c.take()
    r = c.say("stop")
    assert (r.phase, r.action_taken, len(r.messages)) == ("OPTED_OUT", "opted_out", 1)
    assert c.row["stop_requested_at"] is None and c.writes("opt_out") == [("opt_out", {})]
    assert not ctx.chat.override_stop(c.cid, ME)
