"""Fills a local database with 42 invented chats that cover every state. Never uses real customer data.

PYTHONPATH=src .venv/bin/python -m fakes.seed          # adds them to DATABASE_URL
PYTHONPATH=src .venv/bin/python -m fakes.seed --reset  # empties that local database first
"""

import sys
from datetime import timedelta

from core import context, conversations, events, handoffs, messages, proposals, settings
from core.context import Context
from core.secrets import ensure_tenant
from core.types import Ndr, WriteResult

BRANDS = ["boAt", "Plum", "Wakefit", "Snitch", "Mamaearth", "Bewakoof", "Lenskart Lite", "Sugar Cosmetics"]
REASONS = [
    "CUSTOMER_NOT_REACHABLE",
    "ADDRESS_ISSUE",
    "FUTURE_DELIVERY_REQUESTED",
    "COD_NOT_READY",
    "CUSTOMER_REFUSED",
]
ITEMS = ["Trimmer", "Face wash", "Pillow", "Cotton T-shirt", "Kurta"]
NAMES = ["Asha Test", "Ravi Test", "Meena Test", "Imran Test", "Divya Test"]
SAID = {
    "en": "Please come tomorrow evening",
    "hi": "कल शाम को आइए",
    "hinglish": "Kal shaam ko bhej do",
    "ta": "நாளை மாலை வாருங்கள்",
    "tanglish": "Naalai maalai vaanga",
}
STATES = [
    "NEW", "AWAITING_CUSTOMER", "COLLECTING", "AWAITING_CONFIRMATION", "WRITING", "SLOT_OFFERED", "BOOKED",
    "RETURNING", "CLOSED_POLITELY", "OPTED_OUT", "desk:stop_check", "desk:write_unknown", "desk:write_rejected",
    "desk:fixed_no_slot", "desk:asked_human", "desk:change_after_booking", "desk:unclear", "desk:no_reply",
    "desk:costly_return", "desk:call_first", "desk:reopened", "desk:bot_failed", "desk:not_found", "desk:serious", "human", "stop_popup",
    "stop_overridden",
]  # fmt: skip


def seed(ctx: Context, copies: int = 2) -> list:
    """`ctx` must have the fake courier and the fake chat. Returns the chat ids, in the order of STATES."""
    now, ids = ctx.clock.now(), []
    with ctx.db.tx() as conn:
        ref = ensure_tenant(conn, ctx.box, ctx.settings.tms_api_key, "live")
    for i in range(copies * len(STATES)):
        state, lang = STATES[i % len(STATES)], list(SAID)[i % len(SAID)]
        ndr = Ndr(
            ndr_id=f"NDRSEED{i:04}", awb=f"AWBSEED{i:04}", reason_code=REASONS[i % 5],
            attempted_at=now - timedelta(minutes=12 + 17 * i), brand=BRANDS[i % 8], attempt_no=1 + i % 2,
            cod_amount=199 + 50 * (i % 9), item_name=ITEMS[i % 5], customer_name=NAMES[i % 5], phone=f"000000{i:04}",
            preferred_language=lang if lang in ("en", "hi", "ta") else None, courier_remark="Invented for local testing",
            address={"line1": f"{i} Example Street", "city": "Pune", "pincode": "411001"},
        )  # fmt: skip
        with ctx.db.tx() as conn:
            cid, new = conversations.create_for_ndr(
                conn, ctx.box, ndr, ref, "live", "seed", now, contact=False
            )
        if new:
            ctx.courier.add(ndr)
            _advance(ctx, cid, state, lang, now)
        ids.append(cid)
    return ids


def _advance(ctx: Context, cid, state: str, lang: str, now) -> None:
    if state == "NEW":
        return
    ctx.chat.start(cid)
    with ctx.db.tx() as conn:
        conversations.update(conn, cid, language=lang)
        if state in ("AWAITING_CUSTOMER", "desk:no_reply"):
            if state == "desk:no_reply":
                events.record(conn, "reminder_sent", now, cid)
                conversations.update(conn, cid, reminder_sent_at=now)
                handoffs.open(conn, cid, "no_reply", now)
            return
        messages.save_customer(conn, cid, SAID[lang], now)
    if state == "OPTED_OUT":
        ctx.chat.opt_out(cid, "customer")
        return
    if state in ("human", "stop_popup", "stop_overridden"):
        with ctx.db.tx() as conn:
            handoffs.open(conn, cid, "asked_human", now)
            conversations.change_owner(conn, cid, "human:Fatima", 0, now)
            messages.send(
                conn, cid, "Hello, this is Fatima from the delivery team.", now, sender="human:Fatima"
            )
            if state != "human":
                if not conversations.override_allowed(
                    conn
                ):  # the demo shows what the switch does when it is on
                    conversations.allow_override(conn, True, "human:Ritu", now)
                conversations.request_stop(conn, cid, now, popup_s=600)
            if state == "stop_overridden":
                conversations.override_stop(conn, cid, "human:Fatima", now)
                messages.send(conn, cid, "Sorry, did you mean stop the delivery?", now, sender="human:Fatima")
        return
    write = {
        "WRITING": ("reattempt", WriteResult("unknown")),
        "SLOT_OFFERED": ("address", WriteResult("succeeded")),
        "BOOKED": ("reattempt", WriteResult("succeeded")),
        "RETURNING": ("rto", WriteResult("succeeded")),
        "desk:write_unknown": ("reattempt", WriteResult("unknown", "mismatch")),
        "desk:write_rejected": ("reattempt", WriteResult("rejected", "BAD_DATE")),
        "desk:fixed_no_slot": ("payment_mode", WriteResult("succeeded")),
        "desk:change_after_booking": ("reattempt", WriteResult("succeeded")),
        "desk:call_first": ("reattempt", WriteResult("succeeded")),
    }.get(state)
    if write or state == "AWAITING_CONFIRMATION":
        op, result = write or ("reattempt", None)
        day, slot = context_slot(ctx)
        payload = {
            "reattempt": {"date": day, "slot": slot},
            "address": {"line1": "14 Example Street", "landmark": "water tank", "pincode": "411001"},
            "payment_mode": {"mode": "prepaid"},
            "rto": {"reason": "customer_refused"},
        }[op]
        with ctx.db.tx() as conn:
            p = proposals.create(conn, cid, op, payload, "customer", now)
            sent = messages.send(conn, cid, f"Shall I save this? ({op})", now, template_id="read_back")
            proposals.mark_read_back(conn, p["id"], sent.seq)
            events.record(conn, "read_back", now, cid, op=op, version=p["version"])
            conversations.update(conn, cid, phase="AWAITING_CONFIRMATION")
        if result:
            with ctx.db.tx() as conn:
                row, _ = messages.save_customer(conn, cid, "ok", now)
                events.record(conn, "customer_yes", now, cid, actor="customer", seq=row["seq"])
            ctx.courier.next_results = [result]
            ctx.courier.commit(p["id"], f"message:{row['seq']}", 0, 0)
    with ctx.db.tx() as conn:
        if state.startswith("desk:") and state not in ("desk:write_unknown", "desk:write_rejected"):
            if state == "desk:stop_check":
                conversations.update(conn, cid, stop_check=True)
                events.record(conn, "stop_check", now, cid)
            handoffs.open(conn, cid, state.removeprefix("desk:"), now)
        elif state in ("COLLECTING", "CLOSED_POLITELY"):
            conversations.update(conn, cid, phase=state)


def context_slot(ctx: Context) -> tuple[str, str]:
    from core import dates

    day, slot = dates.next_slots(ctx.clock.now(), 1, ctx.settings.slot_starts)[0]
    return day.isoformat(), slot


def main() -> None:
    s = settings.load()
    if not any(h in s.database_url for h in ("//localhost", "//127.0.0.1", "@localhost", "@127.0.0.1")):
        raise SystemExit("Seeding only works on a local database")
    ctx = context.build(settings.load({**_env(s), "FAKES": "reader,courier,chat,console"}))
    ctx.db.open()
    ctx.db.apply_schema()
    if "--reset" in sys.argv:
        with ctx.db.tx() as conn:
            t = conn.execute(
                "SELECT string_agg(quote_ident(tablename), ',') AS t FROM pg_tables WHERE schemaname = 'public'"
            )
            conn.execute("SET LOCAL app.empty_all = 'on'")  # the override report is guarded against this
            conn.execute(f"TRUNCATE {t.fetchone()['t']} RESTART IDENTITY CASCADE")
    print(f"{len(seed(ctx))} chats ready")
    ctx.db.close()


def _env(s: settings.Settings) -> dict[str, str]:
    return {k: getattr(s, k.lower()) for k in settings.REQUIRED}


if __name__ == "__main__":
    main()
