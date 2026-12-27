"""Reads for the live list and the conversation view. Both are polled, so neither calls the courier system."""

from datetime import datetime, timedelta
from uuid import UUID

from psycopg import Connection

from console import words
from console.auth import Session
from console.card import UNSETTLED, card
from core import calls, conversations, dates
from core.clock import IST
from core.context import Context
from core.types import DESK_REASONS, LANGS, PHASES, SLOTS

PAGE = 50
GROUPS = (
    "STOP check",
    "Write unknown",
    "Fixed, no slot",
    "Asked for a person or a change",
    "Other desk cases",
    "No reply",
    "Everything else",
)
FILTERS = {
    "state": "c.phase = %(state)s",
    "desk_reason": "c.desk_reason = %(desk_reason)s",
    "failure_reason": "e.reason_code = %(failure_reason)s",
    "brand": "e.brand = %(brand)s",
    "language": "c.language = %(language)s",
    "mode": "(c.mode = 'live') = (%(mode)s = 'live')",  # live, or test (test hooks and demo)
    "find": """(strpos(upper(c.awb), upper(%(find)s)) > 0
                OR strpos(lower(e.customer_name), lower(%(find)s)) > 0)""",  # part of the number or of the name
}
GROUP_SQL = """CASE
  WHEN NOT c.suppressed AND (c.stop_requested_at IS NOT NULL OR c.stop_check OR c.desk_reason = 'stop_check') THEN 0
  WHEN c.desk_reason = 'write_unknown' THEN 1
  WHEN c.desk_reason = 'fixed_no_slot' THEN 2
  WHEN c.desk_reason IN ('asked_human', 'change_after_booking') THEN 3
  WHEN c.phase = 'NEEDS_DESK' AND c.desk_reason IS DISTINCT FROM 'no_reply' THEN 4
  WHEN c.desk_reason = 'no_reply' THEN 5
  ELSE 6 END"""


def options(conn: Connection) -> dict:
    """The six filters, as [code, words] pairs."""
    brands = [
        r["brand"]
        for r in conn.execute("SELECT DISTINCT brand FROM ndr_event WHERE brand <> '' ORDER BY brand")
    ]
    seen = {r["reason_code"] for r in conn.execute("SELECT DISTINCT reason_code FROM ndr_event")}
    reasons = [*words.REASON, *sorted(seen - set(words.REASON) - {None, ""})]
    return {
        "state": [[p, words.PHASE[p]] for p in PHASES],
        "desk_reason": [[r, words.DESK[r]] for r in DESK_REASONS],
        "failure_reason": [[r, words.REASON.get(r, r)] for r in reasons],
        "brand": [[b, b] for b in brands],
        "language": [[code, words.LANGUAGE[code]] for code in LANGS],
        "mode": [["live", "Live"], ["test", "Test"]],
    }


def chat_list(conn: Connection, filters: dict[str, str], page: int) -> dict:
    """50 chats a page: the queue groups in order, oldest first inside each. "Oldest" is how long it has
    waited: since the STOP, else since it came to the desk, else since the chat started."""
    used = {k: v for k, v in filters.items() if v and k in FILTERS}
    where = " AND ".join(["true", *(FILTERS[k] for k in used)])
    source = f"""FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id
                 LEFT JOIN handoff h ON h.conversation_id = c.id AND h.closed_at IS NULL WHERE {where}"""
    total = conn.execute(f"SELECT count(*) AS n {source}", used).fetchone()["n"]
    pages = max(1, -(-total // PAGE))
    page = min(max(1, page), pages)
    rows = conn.execute(
        f"""SELECT c.id, c.awb, c.mode, c.phase, c.desk_reason, c.owner, c.language, c.suppressed,
              c.stop_requested_at, c.stop_check, c.stop_override_by, e.brand, e.reason_code, e.customer_name,
              coalesce(c.stop_requested_at, h.created_at, c.created_at) AS since, {GROUP_SQL} AS grp,
              last.body AS last_text, last.sender AS last_sender,
              EXISTS (SELECT 1 FROM stop_override o WHERE o.conversation_id = c.id) AS overridden
            FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id
            LEFT JOIN handoff h ON h.conversation_id = c.id AND h.closed_at IS NULL
            LEFT JOIN LATERAL (SELECT body, sender FROM message m WHERE m.conversation_id = c.id
                               ORDER BY seq DESC LIMIT 1) last ON true
            WHERE {where}
            ORDER BY grp, (c.stop_requested_at IS NULL), since, c.awb, c.id
            LIMIT {PAGE} OFFSET %(offset)s""",
        {**used, "offset": (page - 1) * PAGE},
    ).fetchall()
    return {
        "total": total,
        "page": page,
        "pages": pages,
        "groups": list(GROUPS),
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
                "failure_reason": r["reason_code"],
                "language": r["language"],
                "owner": None if r["owner"] == "bot" else words.person(r["owner"]),
                "stop_waiting": r["stop_requested_at"] is not None,
                "maybe_stop": r["stop_check"],
                "overridden": r["overridden"],
                "since": r["since"].isoformat(),
                "last_from_customer": r["last_sender"] == "customer",
                "last_text": words.hide_phones(r["last_text"] or "")[:120],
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
            "SELECT (detail->>'seq')::int AS seq FROM event WHERE conversation_id = %s AND kind = 'flagged'",
            (conversation_id,),
        )
    }
    out = []
    for m in rows:
        sender = m["sender"]
        text = words.hide_phones(m["body"]) if sender == "customer" else m["body"]
        item = {
            "id": str(m["id"]),
            "seq": m["seq"],
            "from": sender if sender in ("customer", "bot") else "operator",
            "name": words.person(sender) if sender.startswith("human:") else None,
            "text": text,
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
                "checked": m["label_at"] is not None,
                "right": m["reader_right"],
            }
        out.append(item)
    return out


def _maybe_stop(conn: Connection, conv: dict) -> bool:
    """A possible STOP that nobody has answered yet: the chat is marked, or since the last message from a person
    the reader paused, hinted at a STOP, or the chat part logged a stop check."""
    if conv["suppressed"]:
        return False
    if conv["stop_check"]:
        return True
    if conv["owner"] == "bot":
        return False
    row = conn.execute(
        """WITH said AS (SELECT coalesce(max(created_at), '-infinity') AS at FROM message
                         WHERE conversation_id = %(id)s AND sender LIKE 'human:%%')
           SELECT EXISTS (SELECT 1 FROM message_reading r, said WHERE r.conversation_id = %(id)s
                    AND r.created_at > said.at AND (r.status = 'pause' OR r.signals->>'stop_hint' = 'true'))
               OR EXISTS (SELECT 1 FROM event e, said WHERE e.conversation_id = %(id)s
                    AND e.kind = 'stop_check' AND e.at > said.at) AS yes""",
        {"id": conv["id"]},
    ).fetchone()
    return row["yes"]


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
    stopped = conn.execute(
        "SELECT actor FROM event WHERE conversation_id = %s AND kind = 'opted_out' ORDER BY id DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()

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
    for w in mine:  # the courier part may not refresh the saved copy after an address change
        if w["op"] == "address" and w["state"] == "succeeded":
            address = {**address, **w["body"]}
    paid_online = any(w["op"] == "payment_mode" and w["state"] == "succeeded" for w in mine)
    payment = (conv["shipment"] or {}).get("payment_mode") or ndr["payment_mode"]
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
            "maybe_stop": _maybe_stop(conn, conv),
            "override_by": words.person(overrode) if overrode else None,
            "customer_url": f"/c/{conv['public_token']}",
        },
        "customer": {
            "name": ndr["customer_name"],
            "phone": f"••••{ndr['phone_last4']}" if ndr["phone_last4"] else None,
        },
        "shipment": {
            "failure_reason": words.REASON.get(ndr["reason_code"], ndr["reason_code"]),
            "courier_remark": words.hide_phones(ndr["courier_remark"] or ""),
            "attempt_no": ndr["attempt_no"],
            "attempted_at": ndr["attempted_at"].isoformat(),
            "payment_mode": "PREPAID_PENDING" if paid_online else payment,
            "cod_amount": ndr["cod_amount"],
            "item_name": ndr["item_name"],
            "address": {k: address.get(k) or "" for k in ("line1", "landmark", "city", "pincode")},
        },
        "stop": stop,
        "call": call and {"by": call["answered_by"] and words.person(call["answered_by"])},
        "messages": _messages(conn, conversation_id),
        "card": card(conv, mine, read_back, overrode),
        "reply_locked": why_locked(conn, conv, session),
        "booking": {
            "locked": why_no_booking(conv, session, writes),
            "stuck": stuck_write(writes) is not None and conv["owner"] == session.actor,
            "slots": slots,
            "brand_blocks": [op for op in words.OP if op != "opt_out" and op not in allowed],
        },
    }
