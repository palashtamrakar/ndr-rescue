"""Reads for the live list and the conversation view. Both are polled, so neither calls the courier system."""

from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from console import words
from console.auth import Session, name_of
from console.card import UNSETTLED, card, guesses
from core import calls, conversations, dates, handoffs
from core.clock import IST
from core.context import Context
from core.types import DESK_REASONS, LANGS, PHASES, SLOTS

PAGE = 50
GROUPS = (
    "May have said STOP",
    "Serious report",
    "Change not confirmed",
    "Waiting for our answer",
    "No delivery time yet",
    "Wants a person or a change",
    "Other desk cases",
    "No reply",
    "Nothing to do",
)
# The views above the list. A STOP that waits for an answer is in every one of them: it cannot wait for a click
STOP_WAITS = "(c.stop_requested_at IS NOT NULL AND NOT c.suppressed)"
FREE = f"(h.id IS NOT NULL AND c.owner = 'bot' AND NOT c.suppressed OR {STOP_WAITS})"
MINE = f"(c.owner = %(me)s OR {STOP_WAITS})"
WAITS = "(wait.at IS NOT NULL AND NOT c.suppressed)"
FILTERS = {
    "state": "c.phase = %(state)s",
    "desk_reason": f"""(c.desk_reason = %(desk_reason)s OR EXISTS (SELECT 1 FROM event a
        WHERE a.conversation_id = c.id AND a.kind = 'handed_to_desk' AND a.detail->>'case' = h.id::text
          AND a.detail->>'reason' = %(desk_reason)s AND NOT EXISTS (SELECT 1 FROM event b
            WHERE b.conversation_id = c.id AND b.kind = 'handed_to_desk' AND b.detail->>'case' = h.id::text
              AND b.id > a.id AND (b.detail->>'solved' = %(desk_reason)s OR b.detail->>'solved' = 'all'
                AND %(desk_reason)s NOT IN {handoffs.STAYS}))))""",  # also a reason behind a more urgent one
    "failure_reason": "e.reason_code = %(failure_reason)s",
    "brand": "e.brand = %(brand)s",
    "language": "c.language = %(language)s",
    "mode": "(c.mode = 'live') = (%(mode)s = 'live')",  # live, or test (test hooks and demo)
    "who": f"""CASE %(who)s WHEN 'free' THEN {FREE} WHEN 'mine' THEN {MINE} ELSE {WAITS} END""",
    "find": """(strpos(upper(c.awb), upper(%(find)s)) > 0
                OR strpos(lower(e.customer_name), lower(%(find)s)) > 0)""",  # part of the number or of the name
}
GROUP_SQL = """CASE
  WHEN NOT c.suppressed AND (c.stop_requested_at IS NOT NULL OR c.stop_check OR c.desk_reason = 'stop_check') THEN 0
  WHEN c.desk_reason = 'serious' THEN 1
  WHEN c.desk_reason = 'write_unknown' THEN 2
  WHEN c.owner <> 'bot' AND last.sender = 'customer' AND NOT c.suppressed THEN 3
  WHEN c.desk_reason = 'fixed_no_slot' THEN 4
  WHEN c.desk_reason IN ('asked_human', 'change_after_booking', 'costly_return', 'reopened') THEN 5
  WHEN c.phase = 'NEEDS_DESK' AND c.desk_reason IS DISTINCT FROM 'no_reply' THEN 6
  WHEN c.desk_reason = 'no_reply' THEN 7
  ELSE 8 END"""
# `h` is the open case, `last` the newest message, `said` the customer's newest message with its reading, and `wait.at`
# the time since when the customer waits for an answer.
CHATS = f"""FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id
  LEFT JOIN handoff h ON h.conversation_id = c.id AND h.closed_at IS NULL
  LEFT JOIN LATERAL (SELECT body, sender FROM message m WHERE m.conversation_id = c.id
                     ORDER BY seq DESC LIMIT 1) last ON true
  LEFT JOIN LATERAL (SELECT {conversations.WAITS_SINCE} AS at) wait ON true"""
# A case nobody has taken, or a customer whose operator does not answer, for longer than DESK_OVERDUE_MIN
OVERDUE = """(NOT c.suppressed AND CASE WHEN c.owner = 'bot' THEN h.id IS NOT NULL AND h.created_at <= %(late)s
  ELSE wait.at IS NOT NULL AND wait.at <= %(late)s END)"""
LATELY = "14 days"  # who logged in since then can be given a case


def options(conn: Connection) -> dict:
    """The filters, as [code, words] pairs."""
    brands = [
        r["brand"]
        for r in conn.execute("SELECT DISTINCT brand FROM ndr_event WHERE brand <> '' ORDER BY brand")
    ]
    seen = {r["reason_code"] for r in conn.execute("SELECT DISTINCT reason_code FROM ndr_event")}
    reasons = [*words.REASON, *sorted(seen - set(words.REASON) - {None, ""})]
    return {
        "state": [[p, words.PHASE[p]] for p in PHASES],
        "desk_reason": [[r, words.DESK[r]] for r in DESK_REASONS],
        "failure_reason": [[r, words.failure(r)] for r in reasons],
        "brand": [[b, b] for b in brands],
        "language": [[code, words.LANGUAGE[code]] for code in LANGS],
        "mode": [["live", "Live"], ["test", "Test"]],
        "who": [["free", "Free cases"], ["mine", "My chats"], ["waits", "Customer waits"]],
    }


def chat_list(
    ctx: Context, conn: Connection, filters: dict[str, str], page: int, me: str = "", late: datetime | None = None
) -> dict:
    """50 chats a page: the queue groups in order. Inside each, the free cases come before the taken ones, then the
    overdue ones, then the oldest. "Oldest" is how long it has waited: since the STOP, else since it came to the desk,
    else since the chat started. A case from before `late` is overdue."""
    now, hours = ctx.clock.now(), ctx.settings.desk_hours
    used = {k: v for k, v in filters.items() if v and k in FILTERS}
    where = " AND ".join(["true", *(FILTERS[k] for k in used)])
    used |= {"me": me, "late": late}
    counts = conn.execute(
        f"SELECT count(*) AS n, count(*) FILTER (WHERE {GROUP_SQL} < {len(GROUPS) - 1}) AS desk {CHATS} WHERE {where}",
        used,
    ).fetchone()
    total = counts["n"]
    groups = conn.execute(f"SELECT {GROUP_SQL} AS grp, count(*) AS n {CHATS} WHERE {where} GROUP BY 1", used)
    views = conn.execute(
        f"""SELECT count(*) AS all, count(*) FILTER (WHERE {FREE}) AS free, count(*) FILTER (WHERE {MINE}) AS mine,
              count(*) FILTER (WHERE {WAITS}) AS waits {CHATS}""",
        {"me": me},
    ).fetchone()
    pages = max(1, -(-total // PAGE))
    page = min(max(1, page), pages)
    rows = conn.execute(
        f"""SELECT c.id, c.awb, c.mode, c.phase, c.desk_reason, c.owner, c.language, c.suppressed,
              c.stop_requested_at, c.stop_check, c.stop_override_by, e.brand, e.reason_code, e.customer_name,
              e.attempt_no, coalesce(c.shipment->>'payment_mode', e.payment_mode) AS payment_mode,
              coalesce((c.shipment->>'cod_amount')::numeric, e.cod_amount) AS cod_amount, coalesce(c.stop_requested_at, h.created_at, c.created_at) AS since, {GROUP_SQL} AS grp,
              h.id IS NOT NULL AS at_desk, last.body AS last_text, last.sender AS last_sender, said.*,
              wait.at IS NOT NULL AND NOT c.suppressed AS waits, {OVERDUE} AS overdue,
              EXISTS (SELECT 1 FROM stop_override o WHERE o.conversation_id = c.id) AS overridden
            {CHATS}
            LEFT JOIN LATERAL (SELECT m.body, r.status, r.why, r.signals FROM message m
                               LEFT JOIN message_reading r ON r.message_id = m.id
                               WHERE m.conversation_id = c.id AND m.sender = 'customer'
                               ORDER BY m.seq DESC LIMIT 1) said ON true
            WHERE {where}
            ORDER BY grp, (c.stop_requested_at IS NULL), (c.owner <> 'bot'), overdue DESC, since, c.awb, c.id
            LIMIT {PAGE} OFFSET %(offset)s""",
        {**used, "offset": (page - 1) * PAGE},
    ).fetchall()
    # Every page and filter: what must be noticed at once. Test chats make no noise.
    urgent = conn.execute(
        f"""SELECT c.id, {OVERDUE} AS overdue {CHATS} WHERE c.mode = 'live' AND ({OVERDUE}
              OR c.owner = 'bot' AND {GROUP_SQL} <= 1) ORDER BY c.id""",
        {"late": late},
    ).fetchall()
    cases = handoffs.reasons_of(conn, [r["id"] for r in rows if r["at_desk"]])
    # A case shows what the customer said last, not what the bot answered
    from_customer = lambda r: r["last_sender"] == "customer" or r["at_desk"] and r["body"] is not None
    return {
        "overdue": sum(r["overdue"] for r in urgent),
        "alerts": [str(r["id"]) for r in urgent],
        "total": total,
        "page": page,
        "need_desk": counts["desk"],  # on every page, not only this one
        "pages": pages,
        "groups": list(GROUPS),
        "group_counts": {r["grp"]: r["n"] for r in groups},
        "views": views,
        "chats": [
            {
                "id": str(r["id"]),
                "awb": r["awb"],
                "brand": r["brand"],
                "name": r["customer_name"],
                "test": r["mode"] != "live",
                "group": r["grp"],
                "phase": r["phase"],
                "desk_reason": r["desk_reason"],
                "also": cases.get(r["id"], [])[1:],
                "overdue": bool(r["overdue"]),
                "waits": r["waits"],
                "guesses": guesses(r) if r["at_desk"] and r["desk_reason"] != "serious" else [],
                "attempt_no": r["attempt_no"],
                "attempt": words.ordinal(r["attempt_no"] or 1),
                "cash": float(r["cod_amount"]) if r["payment_mode"] == "COD" and r["cod_amount"] else None,
                "failure_reason": r["reason_code"],
                "language": r["language"],
                "owner": None if r["owner"] == "bot" else words.person(r["owner"]),
                "stop_waiting": r["stop_requested_at"] is not None,
                "maybe_stop": r["stop_check"],
                "overridden": r["overridden"],
                "since": r["since"].isoformat(),
                # For a case the minutes the desk was open, so that a night does not look like a day of waiting
                "waited": int(dates.desk_minutes(r["since"], now, hours)) if r["at_desk"] else None,
                "last_from_customer": from_customer(r),
                "last_text": words.hide_phones((r["body"] if from_customer(r) else r["last_text"]) or "")[:120],
            }
            for r in rows
        ],
    }


def my_stops(conn: Connection, session: Session) -> list[str]:
    """My chats with a STOP pop-up waiting, so it shows wherever I am in the console."""
    rows = conn.execute(
        """SELECT id FROM conversation WHERE owner = %s AND stop_requested_at IS NOT NULL AND NOT suppressed
           ORDER BY stop_requested_at""",
        (session.actor,),
    )
    return [str(r["id"]) for r in rows]


def ringing(conn: Connection, session: Session, now: datetime) -> list[dict]:
    """Customers calling right now, longest first. An operator who has the chat is the only one who may answer."""
    return [
        {
            "id": str(r["id"]),
            "conversation_id": str(r["conversation_id"]),
            "awb": r["awb"],
            "brand": r["brand"],
            "name": r["customer_name"],
            "language": words.LANGUAGE[r["language"]],
            "kept_for": None if r["owner"] in ("bot", session.actor) else words.person(r["owner"]),
        }
        for r in calls.ringing(conn, now)
    ]


def shipment_writes(conn: Connection, tenant_ref: str, awb: str) -> list[dict]:
    """Every write for one shipment, oldest first."""
    return conn.execute(
        """SELECT w.*, p.confirmed_by FROM tms_write w LEFT JOIN proposal p ON p.id = w.proposal_id
           WHERE w.tenant_ref = %s AND w.awb = %s ORDER BY w.created_at, w.revision""",
        (tenant_ref, awb),
    ).fetchall()


def why_locked(conn: Connection, conv: dict, session: Session) -> str | None:
    """Why this person cannot write in this chat right now. The same rules `messages.send` enforces."""
    if conv["suppressed"]:
        return "This customer opted out. Nothing more can be sent."
    if conv["stop_requested_at"]:
        return "Locked: a STOP is waiting for an answer."
    if conv["owner"] == "bot":
        return "The bot has this chat. Take it over to write."
    if conv["owner"] != session.actor:
        return f"{words.person(conv['owner'])} has this chat. Take it over to write."
    if conv["stop_override_by"] and conv["stop_override_by"] != session.actor:
        return f"Only {words.person(conv['stop_override_by'])} may write here since their STOP override."
    if conversations.overridden_by(conn, conv["id"]) and not conversations.override_allowed(conn):
        return "This customer said STOP, and overriding is switched off. Close the case to opt them out."
    if conversations.stop_waits_elsewhere(conn, conv["id"]):
        return "Locked: this customer said STOP in another chat, and it waits for an answer there."
    return None


def stuck_write(writes: list[dict]) -> dict | None:
    """The write that was left for a person, if there is one. It blocks every new booking on the shipment."""
    return next((w for w in writes if w["op"] != "opt_out" and w["state"] == "needs_human"), None)


def why_no_booking(conv: dict, session: Session, writes: list[dict]) -> str | None:
    if conv["suppressed"]:
        return "This customer opted out."
    if conv["stop_requested_at"]:
        return "Answer the STOP pop-up first."
    if conv["owner"] != session.actor:
        return "Take the chat over to book."
    if stuck_write(writes):
        return "An earlier change was never confirmed. Check it with the courier before you book again."
    if any(w["op"] != "opt_out" and w["state"] in UNSETTLED for w in writes):
        return "An earlier write for this shipment is not settled. Do not book again."
    return None


def _real_day(m: dict) -> str | None:
    """The day and time the customer named, as a date, so that nobody has to count from "the day after tomorrow"."""
    day = dates.resolve(m["day"], m["created_at"].astimezone(IST).date()) if m["day"] else None
    return dates.label_en(day, m["slot"]) if day else None


def _messages(conn: Connection, conversation_id: UUID) -> list[dict]:
    rows = conn.execute(
        """SELECT * FROM (SELECT m.*, r.status, r.acts, r.day, r.slot, r.label_at, r.reader_right
             FROM message m LEFT JOIN message_reading r ON r.message_id = m.id
             WHERE m.conversation_id = %s ORDER BY m.seq DESC LIMIT 500) newest ORDER BY seq""",
        (conversation_id,),
    ).fetchall()
    # The timeline's order says what came after the first override, even within the same instant.
    after = {
        r["seq"]
        for r in conn.execute(
            """SELECT (detail->>'seq')::int AS seq FROM event WHERE conversation_id = %(id)s
               AND kind = 'operator_message' AND id > (SELECT min(id) FROM event
                   WHERE conversation_id = %(id)s AND kind = 'stop_overridden')""",
            {"id": conversation_id},
        )
    }
    flagged = {
        r["seq"]
        for r in conn.execute(
            "SELECT (detail->>'seq')::int AS seq FROM event WHERE conversation_id = %s AND kind = 'flagged' AND NOT detail ? 'undone'",
            (conversation_id,),
        )
    }
    out, options = [], []
    for m in rows:
        sender = m["sender"]
        tapped = None
        if sender == "customer":  # "1" says little to the desk, so it sees the words that stood on the button
            tapped = next((o["label"].split(" / ")[0] for o in options if o["send"] == m["body"].strip()), None)
        else:
            options = m["options"] or []
        text = words.hide_phones(m["body"]) if sender == "customer" else m["body"]
        item = {
            "id": str(m["id"]),
            "seq": m["seq"],
            "from": sender if sender in ("customer", "bot") else "operator",
            "name": words.person(sender) if sender.startswith("human:") else None,
            "text": text,
            "tapped": tapped,
            "at": m["created_at"].isoformat(),
            "after_override": m["seq"] in after,
            "flagged": m["seq"] in flagged,
            "buttons": [o.get("label", "") for o in m["options"] or []],
            "reading": None,
        }
        if m["status"]:
            item["reading"] = {
                "status": m["status"],
                "acts": m["acts"] or [],
                "day": m["day"],
                "slot": m["slot"],
                "when": _real_day(m),
                "checked": m["label_at"] is not None,
                "right": m["reader_right"],
            }
        out.append(item)
    return out


def _last_heard(conn: Connection, conv: dict) -> dict | None:
    """The customer's message to look at, with its reading: the last one, or for a possible STOP the one that caused it."""
    return conn.execute(
        """SELECT m.body, r.status, r.why, r.signals FROM message m
           LEFT JOIN message_reading r ON r.message_id = m.id
           WHERE m.conversation_id = %s AND m.sender = 'customer'
           ORDER BY (%s AND coalesce(r.status = 'pause' OR r.signals->>'stop_hint' = 'true', false)) DESC, m.seq DESC
           LIMIT 1""",
        (conv["id"], conv["desk_reason"] == "stop_check"),
    ).fetchone()


def untold(ctx: Context, conn: Connection, conv: dict) -> dict | None:
    """A recorded change that the customer has not heard about, with words ready to send. Only while a person runs the
    chat, because the bot tells its own results, and never while a STOP may be open."""
    if conv["owner"] == "bot" or conv["suppressed"] or conv["stop_requested_at"] or conversations.maybe_stop(conn, conv):
        return None
    done = conn.execute(
        """SELECT e.id, e.detail->>'op' AS op FROM event e WHERE e.conversation_id = %(id)s AND e.kind = 'write_result'
             AND e.detail->>'state' = 'succeeded' AND e.detail->>'op' <> 'opt_out'
             AND e.id > coalesce((SELECT max(m.id) FROM event m WHERE m.conversation_id = %(id)s
                                  AND m.kind IN ('bot_message', 'operator_message')), 0)
           ORDER BY e.id DESC LIMIT 1""",
        {"id": conv["id"]},
    ).fetchone()
    if done is None:
        return None
    body = conn.execute(
        """SELECT body FROM tms_write WHERE conversation_id = %s AND op = %s AND state = 'succeeded'
           ORDER BY settled_at DESC, revision DESC LIMIT 1""",
        (conv["id"], done["op"]),
    ).fetchone()["body"]
    return {"id": done["id"], "text": ctx.chat.result_words(conn, conv["id"], done["op"], body)}


def notes(conn: Connection, conversation_id: UUID) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM desk_note WHERE conversation_id = %s ORDER BY created_at, id", (conversation_id,)
    )
    return [{"by": words.person(r["author"]), "at": r["created_at"].isoformat(), "text": r["body"]} for r in rows]


def colleagues(ctx: Context, conn: Connection, session: Session) -> list[str]:
    """Who can be given a case: everybody who logged in lately and is not blocked."""
    rows = conn.execute(
        f"""SELECT email FROM desk_person WHERE NOT blocked AND email <> %s AND last_login_at > %s - interval '{LATELY}'
            ORDER BY email""",
        (session.email, ctx.clock.now()),
    )
    return [name_of(r["email"]) for r in rows]


def was_closed(conn: Connection, conv: dict) -> bool:
    """A case that ended, and nothing new since."""
    if conv["owner"] != "bot" or conv["phase"] not in ("BOOKED", "RETURNING", "CLOSED_POLITELY"):
        return False
    row = conn.execute(
        """SELECT count(*) AS cases, count(*) FILTER (WHERE closed_at IS NULL) AS open FROM handoff
           WHERE conversation_id = %s""",
        (conv["id"],),
    ).fetchone()
    return row["cases"] > 0 and row["open"] == 0


def view(ctx: Context, conn: Connection, conversation_id: UUID, session: Session) -> dict | None:
    conv = conversations.get(conn, conversation_id)
    if conv is None:
        return None
    now = ctx.clock.now()
    ndr = conversations.ndr_of(conn, conversation_id)
    writes = shipment_writes(conn, conv["tenant_ref"], conv["awb"])
    mine = [w for w in writes if w["conversation_id"] == conversation_id]
    read_back = conn.execute(
        "SELECT op FROM proposal WHERE conversation_id = %s AND status = 'read_back'", (conversation_id,)
    ).fetchone()
    overrode = conversations.overridden_by(conn, conversation_id)
    undone = not conv["suppressed"] and conversations.stop_undone(conn, conv)
    stopped = conn.execute(
        "SELECT actor FROM event WHERE conversation_id = %s AND kind = 'opted_out' ORDER BY id DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()

    last = _last_heard(conn, conv)
    messages = _messages(conn, conversation_id)
    waits = bool(messages) and messages[-1]["from"] == "customer"
    about = handoffs.about(conn, conversation_id, "serious") if conv["desk_reason"] == "serious" else None
    also = handoffs.reasons(conn, conversation_id)[1:]
    call = calls.current(conn, conversation_id)
    stop = None
    if conv["stop_requested_at"] and not conv["suppressed"]:
        total = ctx.settings.stop_popup_s
        left = max(0.0, total - (now - conv["stop_requested_at"]) / timedelta(seconds=1))
        stop = {
            "seconds_left": round(left, 2),
            "total": total,
            "can_override": conv["owner"] == session.actor
            and left > 0
            and conversations.override_allowed(conn),
        }

    today = now.astimezone(IST).date()
    slots = [
        {"date": day.isoformat(), "slot": slot, "label": dates.label_en(day, slot)}
        for day in (today + timedelta(days=n) for n in range(dates.WINDOW_DAYS + 1))
        for slot in SLOTS
        if dates.check(day, slot, now, ctx.settings.slot_starts) is None
    ]
    address = (conv["shipment"] or {}).get("address") or ndr["address"] or {}
    allowed = ctx.brands.get(ndr["brand"]).allowed_actions

    return {
        "chat": {
            "id": str(conv["id"]),
            "awb": conv["awb"],
            "brand": ndr["brand"],
            "test": conv["mode"] != "live",
            "phase": conv["phase"],
            "desk_reason": conv["desk_reason"],
            "owner": None if conv["owner"] == "bot" else words.person(conv["owner"]),
            "mine": conv["owner"] == session.actor,
            "epoch": conv["owner_epoch"],
            "language": conv["language"],
            "opted_out": conv["suppressed"],
            "opted_out_by": stopped["actor"] if stopped else None,
            "maybe_stop": conversations.maybe_stop(conn, conv),
            "override_by": words.person(overrode) if overrode else None,
            "stop_undone": undone,  # the courier still refuses every change, so there is no way back to the bot
            "customer_url": f"/c/{conv['public_token']}",
            "silent": not messages,  # nobody has written to this customer yet
            "older": max(0, messages[0]["seq"] - 1) if messages else 0,  # messages that are not on the page
            "unreadable": bool(last and last["why"] == "unreadable"),  # the bot could not go on from here
        },
        "customer": {
            "name": ndr["customer_name"],
            "phone": f"••••{ndr['phone_last4']}" if ndr["phone_last4"] else None,
        },
        "shipment": {
            "failure_reason": words.failure(ndr["reason_code"]),
            "courier_remark": words.hide_phones(ndr["courier_remark"] or ""),
            "attempt_no": ndr["attempt_no"],
            "attempt": words.ordinal(ndr["attempt_no"] or 1),
            "attempted_at": ndr["attempted_at"].isoformat(),
            "payment_mode": (conv["shipment"] or {}).get("payment_mode") or ndr["payment_mode"],
            "cod_amount": (conv["shipment"] or {}).get("cod_amount", ndr["cod_amount"]) or None,
            "item_name": ndr["item_name"],
            "address": {k: address.get(k) or "" for k in ("line1", "landmark", "city", "pincode")},
        },
        "stop": stop,
        "call": call and {"by": call["answered_by"] and words.person(call["answered_by"])},
        "messages": messages,
        "notes": notes(conn, conversation_id),
        "colleagues": colleagues(ctx, conn, session),
        "can_reopen": not conv["suppressed"] and was_closed(conn, conv),
        "untold": untold(ctx, conn, conv),
        "card": card(conv, mine, read_back, overrode, also, about, last, waits, undone),
        "reply_locked": why_locked(conn, conv, session),
        "booking": {
            "locked": why_no_booking(conv, session, writes),
            "stuck": stuck_write(writes) is not None and conv["owner"] == session.actor,
            "slots": slots,
            "table": [
                {
                    "date": day.isoformat(),
                    "day": "Today" if day == today else f"{day:%a}",
                    "short": f"{day.day} {day:%b}",
                    "free": [slot for slot, free in found.items() if free],
                }
                for day, found in dates.table(now, ctx.settings.slot_starts)
            ],
            "brand_blocks": [op for op in words.OP if op != "opt_out" and op not in allowed],
        },
    }
