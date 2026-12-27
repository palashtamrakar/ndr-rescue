"""Saves the messages that a person checked on the desk's "Check readings" page, to test the reader with.

    DATABASE_URL=postgresql://localhost/my_db .venv/bin/python tools/export_checked.py
    .venv/bin/python tools/export_checked.py --forget      only take out what is older than 90 days

They go to private/checked_messages.jsonl, which git ignores. It prints a number, never a message. These are the words
of customers, so ask the client before you run it on real chats. See docs/reader.md.
"""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from console import checked  # noqa: E402
from core.db import Database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--forget", action="store_true", help="only take out old messages")
    args = parser.parse_args()
    now = datetime.now(UTC)
    if "private/" not in (ROOT / ".gitignore").read_text(encoding="utf-8").split():
        raise SystemExit("Stopped: .gitignore no longer holds private/, so the file could become public.")
    gone = checked.forget(now)
    if args.forget:
        print(f"{gone} old messages taken out.")
        return 0
    url = os.environ.get("DATABASE_URL")  # only from the command, so nobody exports real chats by accident
    if not url:
        raise SystemExit("Set DATABASE_URL in the command itself.")
    database = Database(url)
    database.open()
    try:
        with database.tx() as conn:
            count = checked.export(conn, now)
    finally:
        database.close()
    print(f"{count} checked messages are in private/{checked.FILE}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
