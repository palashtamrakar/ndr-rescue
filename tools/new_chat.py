"""Adds an invented parcel to the running demo and opens the customer's page when the bot has written.

    .venv/bin/python -m tools.new_chat [--why address] [--language hi] [--count 3] [--no-open]

Start the demo first: see "Without the real courier system" in README.md. The parcel goes only to the fake courier
system on this computer. The app looks for new parcels once a minute, so the page can take that long to open.
"""

import argparse
import random
import sys
import time
import webbrowser
from datetime import datetime, timedelta, timezone

import httpx
import psycopg

IST = timezone(timedelta(hours=5, minutes=30))
WHY = {
    "unreachable": "CUSTOMER_NOT_REACHABLE", "address": "ADDRESS_ISSUE", "later": "FUTURE_DELIVERY_REQUESTED",
    "cash": "COD_NOT_READY", "refused": "CUSTOMER_REFUSED",
}  # fmt: skip
LANGUAGES = ("en", "hi", "hinglish", "ta", "tanglish")
ITEMS = (("Plum", "Face wash", 399), ("boAt", "Headphones", 649), ("Snitch", "Cotton T-shirt", 899))
WAIT_S = 90


def parcel(number: int, why: str, language: str) -> dict:
    """One failed delivery, shaped like the courier's feed. `number` makes the parcel and its customer new, so that a
    STOP in one chat does not silence the next."""
    brand, item, price = random.choice(ITEMS)
    return {
        "ndr_id": f"NEW{number}", "awb": f"NEW{number}", "brand": brand, "reason_code": WHY[why],
        "courier_remark": "Invented for the demo", "attempt_no": 1,
        "attempted_at": datetime.now(IST).isoformat(timespec="seconds"), "payment_mode": "COD", "cod_amount": price,
        "customer": {"name": f"Demo {number % 10000:04}", "phone": f"0{number}", "preferred_language": language},
        "address": {"line1": "1 Example Street", "city": "Pune", "pincode": "411001"},
        "items": [{"sku": "S1", "name": item, "qty": 1}],
    }  # fmt: skip


def links(conn: psycopg.Connection, awbs: list[str]) -> dict[str, str]:
    """The secret part of each customer link, for the chats in which the bot has written."""
    rows = conn.execute(
        """SELECT awb, public_token FROM conversation
           WHERE awb = ANY(%s) AND mode = 'live' AND first_contact_at IS NOT NULL""",
        (awbs,),
    )
    return dict(rows.fetchall())


def main() -> None:
    p = argparse.ArgumentParser(description="Start new chats in the demo with the fake courier system")
    p.add_argument("--why", choices=WHY, help="why the delivery failed. Left out: a random one")
    p.add_argument("--language", choices=LANGUAGES, default="en")
    p.add_argument("--count", type=int, choices=range(1, 11), default=1, metavar="1-10")
    p.add_argument("--no-open", action="store_true", help="print the links, open no page")
    p.add_argument("--courier-port", type=int, default=8020)
    p.add_argument("--app-port", type=int, default=8011)
    p.add_argument("--db", default="postgresql://localhost:5432/ndr_demo", help="the demo's database")
    a = p.parse_args()

    numbers = random.sample(range(10**8, 10**9), a.count)
    new = [parcel(n, a.why or random.choice(list(WHY)), a.language) for n in numbers]
    app, waiting = f"http://localhost:{a.app_port}", {row["awb"]: row for row in new}
    try:
        httpx.get(f"{app}/healthz", timeout=5)
        with psycopg.connect(a.db, autocommit=True, connect_timeout=5) as conn:
            links(conn, [])  # before a parcel is added: is this the demo's database?
            sent = httpx.post(
                f"http://127.0.0.1:{a.courier_port}/_fake/ndrs", json={"ndrs": new}, timeout=5
            )
            sent.raise_for_status()
            print(f"Added {len(new)}. The bot writes within a minute.", flush=True)
            until = time.monotonic() + WAIT_S
            while waiting and time.monotonic() < until:
                for awb, token in links(conn, list(waiting)).items():
                    print(f"{awb}  {waiting.pop(awb)['reason_code']}  {app}/c/{token}", flush=True)
                    if not a.no_open:
                        webbrowser.open(f"{app}/c/{token}")
                if waiting:
                    time.sleep(1)
    except (httpx.HTTPError, psycopg.Error) as e:
        sys.exit(f"The demo is not running, or not on these ports: {e}\nStart it as README.md says, then try again.")
    except KeyboardInterrupt:
        sys.exit("\nStopped waiting. The parcels stay in the demo.")
    if waiting:
        sys.exit(f"No message yet for {', '.join(waiting)}. Is the app running with POLL_ENABLED=true?")


if __name__ == "__main__":
    main()
