"""Creating, locking and leasing chats, and recording what a finished write did to them."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from core import events, handoffs, jobs
from core.clock import Clock
from core.db import Database
from core.secrets import Secrets, new_token
from core.types import LANGS, Ndr, WriteResult

FIELDS = {
    "phase", "desk_reason", "stop_check", "language", "open_question", "current_proposal_id", "draft",
    "unsure_count", "shipment", "shipment_at", "first_contact_at", "reminder_sent_at",
}  # fmt: skip
CHAT_JOBS = ("first_contact", "reminder", "silent_handoff", "stop_popup")


class Busy(Exception):
    """Another turn held the chat for too long."""


def scope_key(tenant_ref: str, awb: str, mode: str, phone_hash: str | None, scope: str) -> str:
    """Who an opt-out covers. Test-hook shipments can share one phone number, so they never use it."""
    return (
        f"person:{phone_hash}"
        if scope == "person" and mode == "live" and phone_hash
        else f"{tenant_ref}:{awb}"
    )


def create_for_ndr(
    conn: Connection,
    box: Secrets,
    ndr: Ndr,
    tenant_ref: str,
    mode: str,
    seen_via: str,
    now: datetime,
    opt_out_scope: str = "person",
    contact: bool = True,
) -> tuple[UUID, bool]:
    """Saves the NDR and its chat. Returns (chat id, True if new). A live NDR has one chat; test hooks may
    start several. `contact` schedules the first message for a live chat."""
    phone_hash = box.phone_hash(ndr.phone)
    lang = ndr.preferred_language if ndr.preferred_language in LANGS else None
    event_id = conn.execute(
        """INSERT INTO ndr_event (id, tenant_ref, ndr_id, awb, brand, reason_code, courier_remark, attempt_no,
             attempted_at, payment_mode, cod_amount, item_name, customer_name, phone_hash, phone_last4,
             preferred_language, address, seen_via, seen_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (tenant_ref, ndr_id) DO UPDATE SET ndr_id = excluded.ndr_id RETURNING id""",
        (
            uuid4(), tenant_ref, ndr.ndr_id, ndr.awb, ndr.brand, ndr.reason_code, ndr.courier_remark, ndr.attempt_no,
            ndr.attempted_at, ndr.payment_mode, ndr.cod_amount, ndr.item_name, ndr.customer_name, phone_hash,
            ndr.phone[-4:] or None, lang, Jsonb(ndr.address), seen_via, now,
        ),
    ).fetchone()["id"]  # fmt: skip
    if mode == "live":
        old = conn.execute(
            "SELECT id FROM conversation WHERE ndr_event_id = %s AND mode = 'live'", (event_id,)
        ).fetchone()
        if old:
            return old["id"], False
    key = scope_key(tenant_ref, ndr.awb, mode, phone_hash, opt_out_scope)
    stopped = conn.execute("SELECT 1 FROM opt_out WHERE scope_key = %s", (key,)).fetchone() is not None
    row = conn.execute(
        """INSERT INTO conversation (id, ndr_event_id, tenant_ref, awb, mode, public_token, phase, suppressed,
             language, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT DO NOTHING RETURNING id""",
        (uuid4(), event_id, tenant_ref, ndr.awb, mode, new_token(), "OPTED_OUT" if stopped else "NEW", stopped,
         lang or "en", now),
    ).fetchone()  # fmt: skip
    if row is None:  # the poller and the webhook both saw it
        found = conn.execute(
            "SELECT id FROM conversation WHERE ndr_event_id = %s AND mode = 'live'", (event_id,)
        )
        return found.fetchone()["id"], False
    events.record(
        conn, "ndr_received", now, row["id"], actor="tms", reason=ndr.reason_code, attempt=ndr.attempt_no
    )
    if mode == "live" and contact and not stopped:
        fresh = now - ndr.attempted_at < timedelta(hours=24)
        jobs.schedule(conn, "first_contact", now, row["id"], priority=2 if fresh else 7)
    return row["id"], True


def get(conn: Connection, conversation_id: UUID) -> dict | None:
    return conn.execute("SELECT * FROM conversation WHERE id = %s", (conversation_id,)).fetchone()


def by_token(conn: Connection, token: str) -> dict | None:
    return conn.execute("SELECT * FROM conversation WHERE public_token = %s", (token,)).fetchone()


def ndr_of(conn: Connection, conversation_id: UUID) -> dict:
    """The saved NDR row: brand, reason_code, item_name, cod_amount, preferred_language and so on."""
    return conn.execute(
        "SELECT e.* FROM ndr_event e JOIN conversation c ON c.ndr_event_id = e.id WHERE c.id = %s",
        (conversation_id,),
    ).fetchone()


def lock(conn: Connection, conversation_id: UUID) -> dict:
    """The row, locked until this transaction ends. Always lock the chat before its other rows."""
    return conn.execute("SELECT * FROM conversation WHERE id = %s FOR UPDATE", (conversation_id,)).fetchone()


def update(conn: Connection, conversation_id: UUID, **values) -> None:
    """Changes plain fields. Ownership, STOP and outcome have their own functions and are refused here."""
    if set(values) - FIELDS:
        raise ValueError(f"not allowed here: {', '.join(sorted(set(values) - FIELDS))}")
    data = {
        k: Jsonb(v) if k in ("open_question", "draft", "shipment") and v is not None else v
        for k, v in values.items()
    }
    sets = ", ".join(f"{k} = %({k})s" for k in data)
    conn.execute(f"UPDATE conversation SET {sets} WHERE id = %(id)s", {**data, "id": conversation_id})


@contextmanager
def lease(
    db: Database, clock: Clock, conversation_id: UUID, holder: str, wait_s: float, hold_s: float = 40
) -> Iterator[bool]:
    """One turn at a time per chat. Gives True if it had to wait, so the caller reloads. Raises Busy."""
    waited, left = False, wait_s
    while True:
        now = clock.now()
        with db.tx() as conn:
            got = conn.execute(
                """UPDATE conversation SET lease_owner = %s, lease_until = %s
                   WHERE id = %s AND (lease_until IS NULL OR lease_until < %s)""",
                (holder, now + timedelta(seconds=hold_s), conversation_id, now),
            ).rowcount
        if got:
            break
        if left <= 0:
            raise Busy(str(conversation_id))
        waited = True
        clock.sleep(0.1)
        left -= 0.1
    try:
        yield waited
    finally:
        with db.tx() as conn:
            conn.execute(
                "UPDATE conversation SET lease_owner = NULL, lease_until = NULL WHERE id = %s AND lease_owner = %s",
                (conversation_id, holder),
            )


def suppress(conn: Connection, conversation_id: UUID, by: str, now: datetime, scope: str = "person") -> bool:
    """The local half of STOP, in one transaction. False if it was already done. Also stops the same person's
    other chats when the scope is a person. The caller sends the one confirmation and tells the TMS."""
    conv = lock(conn, conversation_id)
    if conv["suppressed"]:
        return False
    phone = ndr_of(conn, conversation_id)["phone_hash"]
    key = scope_key(conv["tenant_ref"], conv["awb"], conv["mode"], phone, scope)
    conn.execute(
        "INSERT INTO opt_out (scope_key, conversation_id, created_at) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        (key, conversation_id, now),
    )
    ids = [conversation_id]
    if key.startswith("person:"):
        same = conn.execute(
            """SELECT c.id FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id
               WHERE e.phone_hash = %s AND c.mode = 'live' AND NOT c.suppressed AND c.id <> %s
               ORDER BY c.id FOR UPDATE OF c""",
            (phone, conversation_id),
        ).fetchall()
        ids += [r["id"] for r in same]
    for cid in ids:
        conn.execute(
            """UPDATE conversation SET suppressed = true, phase = 'OPTED_OUT', desk_reason = NULL,
                 owner_epoch = owner_epoch + 1, stop_requested_at = NULL, stop_check = false,
                 open_question = NULL, current_proposal_id = NULL WHERE id = %s""",
            (cid,),
        )
        conn.execute(
            "UPDATE proposal SET status = 'void' WHERE conversation_id = %s AND status = 'read_back'", (cid,)
        )
        conn.execute(
            """UPDATE tms_write SET state = 'cancelled', settled_at = %s
               WHERE conversation_id = %s AND state = 'prepared' AND op <> 'opt_out'""",
            (now, cid),
        )
        jobs.cancel(conn, cid, CHAT_JOBS)
        handoffs.close(conn, cid, now)
        events.record(conn, "opted_out", now, cid, actor=by)
    return True


def change_owner(
    conn: Connection, conversation_id: UUID, owner: str, expected_epoch: int, now: datetime
) -> bool:
    """Takeover (owner 'human:<name>') or hand-back ('bot'). Only works if the epoch is what the caller saw, so
    one of two clicks wins. Any draft the bot is writing is dropped, because its epoch is now old."""
    changed = conn.execute(
        """UPDATE conversation SET owner = %s, owner_epoch = owner_epoch + 1
           WHERE id = %s AND owner_epoch = %s AND owner <> %s AND NOT suppressed AND stop_requested_at IS NULL""",
        (owner, conversation_id, expected_epoch, owner),
    ).rowcount
    if not changed:
        return False
    if owner == "bot":
        handoffs.close(conn, conversation_id, now)
        events.record(conn, "handed_back", now, conversation_id, actor="operator")
    else:
        jobs.cancel(conn, conversation_id, ("reminder", "silent_handoff"))
        handoffs.take(conn, conversation_id, owner, now)
        events.record(conn, "taken_over", now, conversation_id, actor=owner)
    return True


def request_stop(conn: Connection, conversation_id: UUID, now: datetime, popup_s: float) -> bool:
    """STOP while a person runs the chat: opens the pop-up, blocks sending and starts the timer."""
    changed = conn.execute(
        """UPDATE conversation SET stop_requested_at = %s, stop_override_by = NULL, stop_override_at = NULL
           WHERE id = %s AND owner <> 'bot' AND NOT suppressed AND stop_requested_at IS NULL""",
        (now, conversation_id),
    ).rowcount
    if changed:
        jobs.schedule(conn, "stop_popup", now + timedelta(seconds=popup_s), conversation_id, priority=0)
        events.record(conn, "stop_requested", now, conversation_id, actor="customer")
    return bool(changed)


def override_stop(conn: Connection, conversation_id: UUID, by: str, now: datetime) -> bool:
    """The operator who runs the chat keeps chatting. False if the pop-up is gone or it is not their chat.
    Always adds a row to the managers' override report, in the same transaction."""
    conv = lock(conn, conversation_id)
    if conv["suppressed"] or conv["stop_requested_at"] is None or conv["owner"] != by:
        return False
    conn.execute(
        """UPDATE conversation SET stop_requested_at = NULL, stop_override_by = %s, stop_override_at = %s
           WHERE id = %s""",
        (by, now, conversation_id),
    )
    conn.execute(
        """INSERT INTO stop_override (id, conversation_id, awb, mode, operator, stop_at, override_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (uuid4(), conversation_id, conv["awb"], conv["mode"], by, conv["stop_requested_at"], now),
    )
    jobs.cancel(conn, conversation_id, ("stop_popup",))
    events.record(conn, "stop_overridden", now, conversation_id, actor=by)
    return True


def apply_write(conn: Connection, conversation_id: UUID, op: str, result: WriteResult, now: datetime) -> None:
    """Moves the chat after a write. The courier part calls this in the same transaction that settles the write.
    The chat part only sends the message. An opted-out chat keeps its phase, but the outcome is still saved."""
    if op == "opt_out" or result.state == "refused":
        return
    if result.state == "unknown":
        if result.code == "mismatch":
            handoffs.open(conn, conversation_id, "write_unknown", now)
        return
    if result.state == "rejected":
        if result.code in ("BAD_PINCODE", "NOT_SERVICEABLE"):
            conn.execute(
                "UPDATE conversation SET phase = 'COLLECTING' WHERE id = %s AND phase = 'WRITING'",
                (conversation_id,),
            )
        elif result.code != "OPTED_OUT":
            handoffs.open(conn, conversation_id, "write_rejected", now)
        return
    phase, outcome = {"reattempt": ("BOOKED", "booked"), "rto": ("RETURNING", "returned")}.get(
        op, ("SLOT_OFFERED", None)
    )
    conn.execute(
        """UPDATE conversation SET phase = CASE WHEN suppressed THEN phase ELSE %s END, desk_reason = NULL,
             outcome = coalesce(%s, outcome), resolved_at = CASE WHEN %s::text IS NULL THEN resolved_at ELSE %s END
           WHERE id = %s""",
        (phase, outcome, outcome, now, conversation_id),
    )
    if outcome:
        jobs.cancel(conn, conversation_id, ("reminder", "silent_handoff"))
        handoffs.close(conn, conversation_id, now)
