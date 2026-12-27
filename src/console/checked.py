"""Messages that a person checked, saved as examples to test the reader with.

One file in `private/`, which git ignores. It holds what the customer wrote, with phone numbers hidden, and what a
person says it meant. No name, no shipment number, no chat. A message leaves the file 90 days after it was written.
Hiding phone numbers is not enough to make a text anonymous: a customer may have typed a name or an address.
"""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from psycopg import Connection

from core import private

KEEP = timedelta(days=90)
FOLDER = Path(__file__).resolve().parents[2] / "private"
FILE = "checked_messages.jsonl"


def export(conn: Connection, now: datetime, folder: Path | None = None) -> int:
    """Writes the file anew, with every checked message that is young enough. Returns how many there are."""
    rows = conn.execute(
        """SELECT m.body, m.created_at, r.language, r.asked_kind, r.asked_act, r.label_act, r.label_day, r.label_slot,
             r.status, r.acts, r.day, r.slot, r.reader_right
           FROM message_reading r JOIN message m ON m.id = r.message_id JOIN conversation c ON c.id = r.conversation_id
           WHERE r.label_at IS NOT NULL AND c.mode = 'live' AND m.sender = 'customer' AND m.created_at > %s
           ORDER BY m.created_at, m.id""",
        (now - KEEP,),
    ).fetchall()
    _write(
        folder or FOLDER,
        [
            {
                "text": private.hide(r["body"]),
                "language": r["language"],
                "asked": r["asked_kind"],
                "asked_act": r["asked_act"],
                "means": {"act": r["label_act"], "day": r["label_day"], "slot": r["label_slot"]},
                "reader": {"status": r["status"], "acts": r["acts"], "day": r["day"], "slot": r["slot"]},
                "right": bool(r["reader_right"]),
                "delete_after": (r["created_at"] + KEEP).isoformat(),
            }
            for r in rows
        ],
    )
    return len(rows)


def forget(now: datetime, folder: Path | None = None) -> int:
    """Takes out every message older than 90 days. The app does it once a day, and the script each time. Returns how
    many went."""
    path = (folder or FOLDER) / FILE
    if not path.exists():
        return 0
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    young = [r for r in rows if datetime.fromisoformat(r["delete_after"]) > now]
    if len(young) < len(rows):
        _write(path.parent, young)
    return len(rows) - len(young)


def _write(folder: Path, rows: list[dict]) -> None:
    """The whole file at once, so a stop halfway leaves the old one. Only this user of the computer may read it."""
    path = folder / FILE
    if not rows:
        path.unlink(missing_ok=True)
        return
    folder.mkdir(mode=0o700, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.unlink(missing_ok=True)
    with open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    fresh.replace(path)
