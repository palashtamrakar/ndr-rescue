import io
import logging
from collections import Counter
from datetime import date, time
from pathlib import Path
from uuid import uuid4

import pytest

from core import log, proposals, secrets, settings
from core.brands import Brands
from core.types import EVENT_KINDS, LANGS, Question, QuestionOption
from fakes import reader


def test_logs_hide_personal_data():
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(log.MaskingFormatter())
    lg = logging.getLogger("test-mask")
    lg.handlers, lg.propagate = [handler], False
    secret = "sk_test_9f8e7d"
    lg.error("phone %s and 98765 43210 and ९८७६५४३२१० pin 560038", "9876543210")
    lg.error("Authorization: Bearer %s api_key=%s", secret, secret)
    lg.error("GET /c/AbCdEf_123 and a@b.example")
    try:
        raise ValueError("Flat 302, Shanti Apartments 9876543210")
    except ValueError:
        lg.exception("turn failed")
    lg.error("chat=20261234 write_result op=reattempt")
    text = out.getvalue()
    assert "chat=20261234 write_result" in text
    for planted in (
        "9876543210",
        "98765 43210",
        "९८७६५४३२१०",
        "560038",
        secret,
        "AbCdEf_123",
        "a@b.example",
        "Shanti",
    ):
        assert planted not in text
    assert "ValueError at test_basics.py" in text


def test_settings_name_what_is_missing_and_hide_secrets(good_env):
    with pytest.raises(SystemExit, match="APP_SECRET.*TMS_API_KEY"):
        settings.load({"DATABASE_URL": "x"})
    full = good_env
    s = settings.load(
        {**full, "FAKES": "reader, chat", "EVAL_ENABLED": "true", "SLOT_STARTS": "08:00,12:00,16:30"}
    )
    assert (
        s.eval_enabled
        and not s.poll_enabled
        and s.fakes == {"reader", "chat"}
        and s.slot_starts["evening"].minute == 30
    )
    assert full["TMS_API_KEY"] not in repr(s) and full["APP_SECRET"] not in repr(s)
    for bad in ({"FAKES": "tms"}, {"READER_MODE": "loud"}):
        with pytest.raises(SystemExit):
            settings.load({**full, **bad})


@pytest.mark.parametrize("name, value", [
    ("REMINDER_MIN", "soon"), ("REMINDER_MIN", "0"), ("HANDOFF_MIN", "nan"), ("STOP_POPUP_S", "-1"),
    ("TURN_DEADLINE_S", "inf"), ("COST_CHAT_INR", "-2"), ("KEEP_DAYS", "1.5"), ("POLL_ENABLED", "ja"),
    ("SLOT_STARTS", "17:00,13:00,09:00"), ("SLOT_STARTS", "09:00,13:00"), ("SLOT_STARTS", "nine,ten,eleven"),
    ("QUIET_HOURS", "21:00"), ("QUIET_HOURS", "21:00-21:00"), ("APP_SECRET", "abc123"), ("OPS_PASSWORD", "1234567"),
    ("MANAGER_PASSWORD", "a good desk password"), ("DATABASE_URL", "mysql://x"), ("TMS_BASE_URL", "tms.example"),
])  # fmt: skip
def test_a_wrong_setting_stops_the_start_and_is_named(good_env, name, value):
    with pytest.raises(SystemExit, match=name) as stop:
        settings.load({**good_env, name: value})
    if name in settings.SHORTEST:
        assert value not in str(stop.value)


def test_quiet_hours_and_fakes_on_a_server(good_env):
    env = good_env
    assert settings.load(env).quiet_hours == (time(21), time(8))
    assert settings.load({**env, "QUIET_HOURS": "22:30-07:00"}).quiet_hours == (time(22, 30), time(7))
    assert settings.load({**env, "QUIET_HOURS": "off"}).quiet_hours is None
    with pytest.raises(SystemExit, match="FAKES"):
        settings.load({**env, "FAKES": "courier", "RENDER": "true"})


def test_the_settings_file(tmp_path):
    file = tmp_path / ".env"
    file.write_text(
        "# a note\n\nPLAIN=abc=1#2   # what it is for\nEMPTY=      # fill this in\nJUST_A_NAME\nMONEY=a$b${PLAIN}\n"
        """HASH="pass #1 'x'"\nSINGLE='two words # here'\nICE='[{"urls": "stun:x"}]'\nBARE=[{"urls": "stun:x"}]\n"""
        "export OLD=1\n"
    )
    ice = '[{"urls": "stun:x"}]'
    assert settings.read_env_file(file) == {
        "PLAIN": "abc=1#2", "EMPTY": "", "MONEY": "a$b${PLAIN}", "HASH": "pass #1 'x'", "SINGLE": "two words # here",
        "ICE": ice, "BARE": ice, "OLD": "1",
    }  # fmt: skip
    assert settings.read_env_file(tmp_path / "none") == {}


def test_keys_are_encrypted_and_phones_hashed(ctx, make_chat):
    make_chat(ctx, phone="+91 00000 12345")
    with ctx.db.tx() as conn:
        t = conn.execute("SELECT * FROM tenant").fetchone()
        assert b"test-tms-key" not in bytes(t["key_encrypted"])
        assert secrets.tenant_key(conn, ctx.box, t["ref"]) == "test-tms-key"
        row = conn.execute("SELECT * FROM ndr_event").fetchone()
    assert row["phone_last4"] == "2345" and "0000012345" not in str(row)
    assert row["phone_hash"] == ctx.box.phone_hash("0000012345") and ctx.box.phone_hash("123") is None


def test_only_one_open_proposal_and_never_during_a_write(ctx, make_chat):
    cid, now = make_chat(ctx), ctx.clock.now()
    make = lambda conn, slot: proposals.create(
        conn, cid, "reattempt", {"date": "2026-12-24", "slot": slot}, "customer", now
    )
    with ctx.db.tx() as conn:
        a, b = make(conn, "evening"), make(conn, "morning")
        assert (a["version"], b["version"]) == (1, 2) and proposals.current(conn, cid)["id"] == b["id"]
        states = conn.execute("SELECT status FROM proposal ORDER BY version").fetchall()
        assert [s["status"] for s in states] == ["superseded", "read_back"]
        conn.execute("UPDATE proposal SET status = 'confirmed' WHERE id = %s", (b["id"],))
        with pytest.raises(proposals.WriteInProgress):
            make(conn, "evening")


def test_question_survives_the_database():
    q = Question("choice", (QuestionOption("request_slot", date(2026, 12, 24), "evening"), QuestionOption("ask_human")),
                 proposal_id=uuid4())  # fmt: skip
    assert Question.from_json(q.to_json()) == q and Question.from_json(None) is None


def test_brands_and_phrases_are_well_formed():
    b = Brands()
    assert b.get("boAt").tone == "friendly" and b.get("never heard of it").tone == "formal"
    assert not b.get("Bombay Shaving Co").show_item and set(b.get(None).languages) == set(LANGS)
    assert len(reader.PHRASES) >= 30 and len(EVENT_KINDS) == 36


def test_ice_servers_are_checked_at_the_start(good_env):
    env = good_env
    good = '[{"urls": "turn:relay.test", "username": "u", "credential": "s3cret"}]'
    loaded = settings.load({**env, "ICE_SERVERS": good, "CALLS_ENABLED": "false"})
    assert loaded.ice_servers[0]["urls"] == "turn:relay.test" and not loaded.calls_enabled
    assert "s3cret" not in repr(loaded)
    for bad in ("stun:x", "{}", '["stun:x"]', '[{"url": "stun:x"}]'):
        with pytest.raises(SystemExit):
            settings.load({**env, "ICE_SERVERS": bad})


def test_every_test_file_has_its_own_name():
    """The test folders are not packages, so two files with one name stop the whole run before the first test."""
    names = Counter(p.name for p in Path(__file__).resolve().parents[1].rglob("test_*.py"))
    assert [name for name, n in names.items() if n > 1] == []
