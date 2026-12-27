"""Checked messages for tests. Invented chats only."""

import json
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest

from console import checked, purge

ROOT = Path(__file__).resolve().parents[2]
REAL_FOLDER = checked.FOLDER  # tests/conftest.py points it somewhere else while the tests run


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "private"


def save(ctx, folder):
    with ctx.db.tx() as conn:
        return checked.export(conn, ctx.clock.now(), folder)


def rows(folder):
    return [json.loads(line) for line in (folder / checked.FILE).read_text(encoding="utf-8").splitlines()]


def test_only_checked_messages_with_hidden_phones(desk, ctx, world, make_chat, folder):
    cid = make_chat(ctx)
    seen = world.reading(cid, text="kal shaam, call 98765 43210", language="hinglish", day="TOMORROW", slot="evening")
    world.reading(cid, text="nobody checked this one")
    desk.post(f"/readings/{seen}/label", {"act": "request_slot", "day": "TOMORROW", "slot": "evening"})
    assert save(ctx, folder) == 1
    (row,) = rows(folder)
    assert row["text"] == "kal shaam, call ••••3210" and row["right"] is True
    assert row["means"] == {"act": "request_slot", "day": "TOMORROW", "slot": "evening"}
    raw = (folder / checked.FILE).read_text(encoding="utf-8")
    conv = world.conv(cid)
    for private in (conv["awb"], str(cid), conv["public_token"], "Fatima", seen):
        assert private not in raw
    assert (folder / checked.FILE).stat().st_mode & 0o077 == 0  # nobody else on this computer can read it


def test_a_message_goes_90_days_after_it_was_written(ctx, world, make_chat, clock, folder, monkeypatch):
    monkeypatch.setattr(checked, "FOLDER", folder)
    cid = make_chat(ctx)
    old = world.reading(cid, text="the old one")
    clock.advance(days=60)
    new = world.reading(cid, text="the new one")
    for message in (old, new):
        with ctx.db.tx() as conn:
            conn.execute(
                "UPDATE message_reading SET label_act = 'confirm', label_at = %s WHERE message_id = %s",
                (clock.now(), message),
            )
    assert save(ctx, folder) == 2  # each keeps its own date
    clock.advance(days=30, minutes=1)
    purge.purge(ctx)  # the app's daily clean-up
    assert [r["text"] for r in rows(folder)] == ["the new one"]
    assert save(ctx, folder) == 1  # and the export does not bring it back
    assert checked.forget(clock.now() + timedelta(days=60)) == 1 and not (folder / checked.FILE).exists()


def test_test_chats_are_left_out(ctx, world, make_chat, folder):
    cid = make_chat(ctx)
    message = world.reading(cid, text="hello")
    world.sql("UPDATE message_reading SET label_act = 'confirm', label_at = now() WHERE message_id = %s", message)
    world.sql("UPDATE conversation SET mode = 'eval' WHERE id = %s", cid)
    assert save(ctx, folder) == 0 and not folder.exists()


def test_git_can_never_take_the_file():
    assert REAL_FOLDER == ROOT / "private"
    assert "private/" in (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert '"private/*"' in (ROOT / "scripts/check_public.py").read_text(encoding="utf-8")
    if (ROOT / ".git").exists():
        path = f"private/{checked.FILE}"
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT, check=False).returncode == 0
