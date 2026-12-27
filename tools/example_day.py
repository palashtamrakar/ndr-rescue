"""Makes the example on the desk's pages "Numbers" and "Check the bot": src/console/web/example.json.

    PYTHONPATH=src .venv/bin/python -m tools.example_day

Invented customers go through the real chat, reader and desk code, with a fake courier system and a clock that is moved
by hand. The app's own code then counts. **We chose what the customers say, so the shares are no result.** The page
says so. Only reviewers see it (REVIEWER_LOGIN). It needs Postgres, and removes its own database.
"""

import json
import os
import random
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import psycopg

from console import labels, metrics, takeover
from console.auth import Session
from core import context, conversations
from core.clock import IST, FakeClock
from core.db import Database
from core.jobs import Runner
from core.secrets import ensure_tenant
from core.settings import Settings
from core.types import Ndr

ADMIN = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost:5432/postgres")
OUT = Path(__file__).resolve().parents[1] / "src/console/web/example.json"
SHOPS = (("Tarang Audio", "Headphones", 1499), ("Neem & Co", "Face wash", 399), ("Dhaaga", "Kurta", 899), ("Roshni", "Desk lamp", 1250))
HOUSE = "House 24, Example Street, near the water tank, 411001"
# how many, language, why the delivery failed, what the customer writes
PLAN = [
    (14, "en", "CUSTOMER_NOT_REACHABLE", ["2", "yes"]),
    (9, "en", "CUSTOMER_NOT_REACHABLE", ["tomorrow evening works for me", "yes please"]),
    (9, "hinglish", "FUTURE_DELIVERY_REQUESTED", ["kal shaam ko bhej dena", "haan"]),
    (7, "hi", "CUSTOMER_NOT_REACHABLE", ["1", "हाँ"]),
    (6, "ta", "CUSTOMER_NOT_REACHABLE", ["1", "ஆம்"]),
    (8, "en", "ADDRESS_ISSUE", ["the address is wrong", HOUSE, "yes", "1", "yes"]),
    (6, "en", "COD_NOT_READY", ["I want to pay online", "yes", "1", "yes"]),
    (7, "en", "CUSTOMER_REFUSED", ["I don't want it, please return it", "yes"]),
    (7, "en", "CUSTOMER_NOT_REACHABLE", ["I want to talk to a person"]),
    (2, "en", "CUSTOMER_REFUSED", ["the box was open and the lamp is broken"]),
    (3, "en", "CUSTOMER_NOT_REACHABLE", ["STOP"]),
    (12, "en", "CUSTOMER_NOT_REACHABLE", []),
]  # fmt: skip


def play(ctx: context.Context) -> dict:
    clock, dice = ctx.clock, random.Random(7)
    runner = Runner(ctx.db, clock, ctx.job_handlers())
    desk = Session("asha@dellivery.com", "operator")
    customers = [(lang, why, said) for n, lang, why, said in PLAN for _ in range(n)]
    dice.shuffle(customers)
    with ctx.db.tx() as conn:
        ref = ensure_tenant(conn, ctx.box, ctx.settings.tms_api_key, "live")
    for n, (lang, why, said) in enumerate(customers):
        shop, item, price = SHOPS[n % len(SHOPS)]
        ndr = Ndr(
            ndr_id=f"EXAMPLE{n:03}", awb=f"EXAMPLE{n:03}", reason_code=why, attempted_at=clock.now() - timedelta(minutes=dice.randint(1, 6)),
            brand=shop, cod_amount=price, item_name=item, customer_name="Example Customer", phone=f"00000{n:05}", preferred_language=lang,
            address={"line1": "1 Example Street", "city": "Pune", "pincode": "411001"},
        )  # fmt: skip
        ctx.courier.add(ndr)
        with ctx.db.tx() as conn:
            cid, _ = conversations.create_for_ndr(conn, ctx.box, ndr, ref, "live", "poll", clock.now())
        clock.advance(minutes=1)
        runner.run_due()
        for text in said:
            clock.advance(minutes=dice.choice((1, 1, 2)))
            ctx.chat.handle_customer_message(cid, text)
        runner.run_due()
        with ctx.db.tx() as conn:
            conv = conversations.get(conn, cid)
        if conv["phase"] == "NEEDS_DESK" and n % 3:  # the desk helps most of them
            clock.advance(minutes=3)
            takeover.take_over(ctx, desk, cid, conv["owner_epoch"])
            clock.advance(minutes=4)
            takeover.close(ctx, desk, cid, conv["owner_epoch"] + 1, "helped")
    clock.advance(minutes=20)
    runner.run_due()
    with ctx.db.tx() as conn:
        numbers, check = metrics.metrics(ctx, conn), labels.queue(conn)
        read = {str(r["message_id"]): r for r in conn.execute("SELECT * FROM message_reading")}
    check["readings"] = different(check["readings"])
    check["waiting"] = len(check["readings"])
    for row in check["readings"]:
        r = read[row["message_id"]]
        asked = r["status"] == "ok" and "request_slot" in (r["acts"] or [])
        row["read_as"] = {"act": labels._read_as(r), "day": r["day"] if asked else None, "slot": r["slot"] if asked else None}
    return {"customers": len(customers), "numbers": numbers, "check": check}


def different(rows: list[dict]) -> list[dict]:
    found = {}
    for row in rows:
        found.setdefault(row["text"], row)
    return list(found.values())[:8]


def main() -> None:
    name = f"ndr_example_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    address = f"{ADMIN.rsplit('/', 1)[0]}/{name}"
    s = Settings(
        database_url=address, app_secret="for the example only", ops_password="example-one", manager_password="example-two",
        hook_secret="example", tms_base_url="http://tms.invalid", tms_api_key="example", fakes=frozenset({"courier"}),
    )  # fmt: skip
    db = Database(address)
    try:
        db.open()
        db.apply_schema()
        found = play(context.build(s, db=db, clock=FakeClock(datetime(2026, 12, 23, 8, 30, tzinfo=IST))))
    finally:
        db.close()
        with psycopg.connect(ADMIN, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    OUT.write_text(json.dumps(found, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    for item in found["numbers"]["top"]:
        print(item["label"], item["display"], item.get("counts", ""))
    print(found["numbers"]["flow"], [(z["label"], z["display"]) for z in found["numbers"]["zeros"]])
    print([(r["text"], r["read_as"]) for r in found["check"]["readings"]])


if __name__ == "__main__":
    main()
