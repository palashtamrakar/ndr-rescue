"""Creating, locking and leasing chats, and recording what a finished write did to them."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from core import calls, events, handoffs, jobs
from core.clock import Clock
from core.db import Database
from core.private import hide_phones
from core.secrets import Secrets, new_token
from core.types import LANGS, Ndr, WriteResult

FIELDS = {
    "phase", "desk_reason", "stop_check", "language", "open_question", "current_proposal_id", "draft",
    "unsure_count", "shipment", "shipment_at", "first_contact_at", "reminder_sent_at",
}  # fmt: skip
CHAT_JOBS = ("first_contact", "reminder", "silent_handoff", "stop_popup")
OPT_OUT_BACKUP = timedelta(minutes=1)  # the caller of suppress() tells the TMS well before this
SETTLED = ("BOOKED", "RETURNING", "CLOSED_POLITELY", "OPTED_OUT")
# Lines of the bot that promise an answer from a person. The desk owes that answer from then on.
PROMISES = ("holding", "desk_human", "desk_change", "desk_not_allowed", "desk_return", "desk_unclear", "desk_no_slot",
            "desk_unconfirmed", "desk_rejected", "call_missed")  # fmt: skip
# Since when the customer of chat `c` waits, or NULL. They wait if nobody has answered their last messages. During a
# desk case they also wait if the bot has promised a person and no person has written since: a promise is no answer.
# The list, the overdue mark and the job that frees a chat all ask this one question.
WAITS_SINCE = f"""least(
  (SELECT min(m.created_at) FROM message m WHERE m.conversation_id = c.id AND m.seq > coalesce(
     (SELECT max(a.seq) FROM message a WHERE a.conversation_id = c.id AND a.sender <> 'customer'), 0)),
  (SELECT min(p.created_at) FROM message p WHERE p.conversation_id = c.id AND p.sender = 'bot'
     AND p.template_id IN {PROMISES}
     AND p.seq > coalesce((SELECT max(a.seq) FROM message a WHERE a.conversation_id = c.id AND a.sender LIKE 'human:%%'), 0)
     AND p.created_at > coalesce((SELECT max(o.closed_at) FROM handoff o WHERE o.conversation_id = c.id), '-infinity')
     AND EXISTS (SELECT 1 FROM handoff o WHERE o.conversation_id = c.id AND o.closed_at IS NULL)))"""


class Busy(Exception):
    """Another turn held the chat for too long."""


def _person_turn(conn: Connection, phone_hash: str | None) -> None:
    """A new parcel of a person and a STOP of the same person take turns, so the STOP never misses the new chat.
    Always after the locks on chats."""
    if phone_hash:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 7264))", (phone_hash,))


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
    rupees = ndr.cod_amount if ndr.cod_amount == int(ndr.cod_amount) else 0  # paise come with the parcel itself
    lang = ndr.preferred_language if ndr.preferred_language in LANGS else None
    event_id = conn.execute(
        """INSERT INTO ndr_event (id, tenant_ref, ndr_id, awb, brand, reason_code, courier_remark, attempt_no,
             attempted_at, payment_mode, cod_amount, item_name, customer_name, phone_hash, phone_last4,
             preferred_language, address, seen_via, seen_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (tenant_ref, ndr_id) DO UPDATE SET ndr_id = excluded.ndr_id RETURNING id""",
        (
            uuid4(), tenant_ref, ndr.ndr_id, ndr.awb, ndr.brand, ndr.reason_code, hide_phones(ndr.courier_remark), ndr.attempt_no,
            ndr.attempted_at, ndr.payment_mode, rupees, ndr.item_name, ndr.customer_name, phone_hash,
            ndr.phone[-4:] or None, lang, Jsonb(ndr.address), seen_via, now,
        ),
    ).fetchone()["id"]  # fmt: skip
    if mode == "live":
        old = conn.execute(
            "SELECT id FROM conversation WHERE ndr_event_id = %s AND mode = 'live'", (event_id,)
        ).fetchone()
        if old:
            return old["id"], False
    if mode == "live":
        _calm_older(conn, tenant_ref, ndr.awb, now)
        _person_turn(conn, phone_hash)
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
        conn, "ndr_received", now, row["id"], actor="tms", reason=ndr.reason_code[:80], attempt=ndr.attempt_no
    )
    if mode == "live" and contact and not stopped and overridden_by(conn, row["id"]):
        _only_people_may_write(conn, row["id"], now)
    elif mode == "live" and contact and not stopped:
        fresh = now - ndr.attempted_at < timedelta(hours=24)
        jobs.schedule(conn, "first_contact", now, row["id"], priority=2 if fresh else 7)
    elif mode == "live" and stopped:  # the courier has to hear it for each parcel of this person
        jobs.schedule(conn, "opt_out_send", now, row["id"], priority=3)
    return row["id"], True


def _calm_older(conn: Connection, tenant_ref: str, awb: str, now: datetime) -> None:
    """The same parcel failed again, so its new chat goes on. The older one sends nothing by itself any more, and a
    case there that waits for the customer ends. Who still writes in the old chat is still answered."""
    for old in conn.execute(
        """SELECT * FROM conversation WHERE tenant_ref = %s AND awb = %s AND mode = 'live' AND owner = 'bot'
             AND NOT suppressed ORDER BY id FOR UPDATE""",
        (tenant_ref, awb),
    ).fetchall():
        jobs.cancel(conn, old["id"], ("first_contact", "reminder", "silent_handoff"))
        if old["phase"] == "NEEDS_DESK" and handoffs.reasons(conn, old["id"]) in (["no_reply"], ["fixed_no_slot"]):
            handoffs.close(conn, old["id"], now)
            update(conn, old["id"], phase="AWAITING_CUSTOMER", desk_reason=None)


def said_stop(conn: Connection, conv: dict) -> bool:
    """Is there a saved STOP for this parcel or this person? Looked up before every message, because a chat may have
    been saved at the same moment as the STOP."""
    return (
        conn.execute(
            """SELECT 1 FROM opt_out o WHERE o.scope_key = %s OR %s = 'live' AND o.scope_key =
                 (SELECT 'person:' || e.phone_hash FROM ndr_event e WHERE e.id = %s)""",
            (f"{conv['tenant_ref']}:{conv['awb']}", conv["mode"], conv["ndr_event_id"]),
        ).fetchone()
        is not None
    )


def stop_undone(conn: Connection, conv: dict) -> bool:
    """Did a manager take back a STOP for this parcel, with no new STOP since? The courier system still refuses every
    change to it, so the bot has nothing to offer and only people write."""
    row = conn.execute(
        "SELECT 1 FROM stop_undo WHERE tenant_ref = %s AND awb = %s LIMIT 1", (conv["tenant_ref"], conv["awb"])
    ).fetchone()
    return row is not None and not said_stop(conn, conv)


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


def lock(conn: Connection, conversation_id: UUID, person: bool = False) -> dict:
    """The row, locked until this transaction ends. Always lock the chat before its other rows. A STOP or an override
    changes every live chat of the `person`: it locks them all first, in one order, so that two of them at the same
    moment do not wait for each other."""
    if person:
        others = [c["id"] for c in _same_person(conn, conversation_id)]
        rows = conn.execute(
            "SELECT * FROM conversation WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            ([conversation_id, *others],),
        ).fetchall()
        return next((r for r in rows if r["id"] == conversation_id), None)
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


def _same_person(conn: Connection, conversation_id: UUID) -> list[dict]:
    """The same person's other live chats that are not opted out. Test-hook chats have none."""
    return conn.execute(
        """SELECT c.* FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id
           WHERE c.mode = 'live' AND NOT c.suppressed AND c.id <> %(id)s AND e.phone_hash =
             (SELECT e2.phone_hash FROM conversation c2 JOIN ndr_event e2 ON e2.id = c2.ndr_event_id
              WHERE c2.id = %(id)s AND c2.mode = 'live')
           ORDER BY c.id""",
        {"id": conversation_id},
    ).fetchall()


def overridden_by(conn: Connection, conversation_id: UUID) -> str | None:
    """Who kept chatting after this person said STOP, here or in another of their live chats. From then on only
    people may write to them, never the bot. Read from the managers' report, so it lasts."""
    row = conn.execute(
        """SELECT o.operator FROM stop_override o JOIN conversation c ON c.id = o.conversation_id
             JOIN ndr_event e ON e.id = c.ndr_event_id, conversation me JOIN ndr_event mine ON mine.id = me.ndr_event_id
           WHERE me.id = %s AND (c.id = me.id
             OR me.mode = 'live' AND c.mode = 'live' AND e.phone_hash = mine.phone_hash)
           ORDER BY o.override_at DESC LIMIT 1""",
        (conversation_id,),
    ).fetchone()
    return row["operator"] if row else None


def stop_waits_elsewhere(conn: Connection, conversation_id: UUID) -> bool:
    """A STOP pop-up is open in another live chat of the same person, so nobody writes to them for now."""
    return (
        conn.execute(
            """SELECT 1 FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id,
                 conversation me JOIN ndr_event mine ON mine.id = me.ndr_event_id
               WHERE me.id = %s AND me.mode = 'live' AND c.mode = 'live' AND c.id <> me.id AND NOT c.suppressed
                 AND c.stop_requested_at IS NOT NULL AND e.phone_hash = mine.phone_hash LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        is not None
    )


def _only_people_may_write(conn: Connection, conversation_id: UUID, now: datetime) -> None:
    """Silences the bot in this chat and puts it in the desk's queue."""
    conn.execute(
        "UPDATE proposal SET status = 'void' WHERE conversation_id = %s AND status = 'read_back'",
        (conversation_id,),
    )
    update(conn, conversation_id, stop_check=True, open_question=None)
    jobs.cancel(conn, conversation_id, CHAT_JOBS)
    handoffs.open(conn, conversation_id, "stop_check", now)


def suppress(conn: Connection, conversation_id: UUID, by: str, now: datetime, scope: str = "person") -> bool:
    """The local half of STOP, in one transaction. False if it was already done. Also stops the same person's
    other chats when the scope is a person. The caller sends the one confirmation and tells the TMS.

    The `opt_out_send` jobs are saved with it. They tell the TMS about the other parcels, and about this one if
    the app dies before the caller can. If the TMS already knows, they make no call.

    A caller that locks the chat itself does it with `person=True`."""
    conv = lock(conn, conversation_id, person=True)
    if conv["suppressed"]:
        return False
    if by == "tms" and stop_undone(conn, conv):  # it only repeats the STOP that a manager has taken back
        if conv["owner"] == "bot" or conv["phase"] == "WRITING":
            handoffs.open(conn, conversation_id, "write_rejected", now)
        return False
    phone = ndr_of(conn, conversation_id)["phone_hash"]
    if conv["mode"] == "live":
        _person_turn(conn, phone)
    key = scope_key(conv["tenant_ref"], conv["awb"], conv["mode"], phone, scope)
    conn.execute(
        "INSERT INTO opt_out (scope_key, conversation_id, created_at) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        (key, conversation_id, now),
    )
    ids = [conversation_id]
    if key.startswith("person:"):
        ids += [c["id"] for c in _same_person(conn, conversation_id)]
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
        calls.end(conn, cid, "stop", now)
        handoffs.close(conn, cid, now)
        events.record(conn, "opted_out", now, cid, actor=by)
        if cid != conversation_id:
            jobs.schedule(conn, "opt_out_send", now, cid, priority=0)
        elif by != "tms":
            jobs.schedule(conn, "opt_out_send", now + OPT_OUT_BACKUP, cid, priority=0)
    return True


def undo_stop(conn: Connection, conversation_id: UUID, by: str, reason: str, now: datetime) -> bool:
    """A manager takes back an opt-out that the customer never meant. False if the chat is not opted out.

    The manager gets the chat, and the bot stays out of it: the courier system keeps its STOP for this parcel, because
    we know no call that takes it back. The person's other chats stay silent until somebody does the same there, but a
    new parcel of theirs is handled as usual. A STOP after this counts like the first one."""
    conv = lock(conn, conversation_id)
    if conv is None or not conv["suppressed"]:
        return False
    phone, keys = ndr_of(conn, conversation_id)["phone_hash"], [f"{conv['tenant_ref']}:{conv['awb']}"]
    if conv["mode"] == "live" and phone:
        _person_turn(conn, phone)
        keys.append(f"person:{phone}")
    stopped = conn.execute(
        "SELECT actor, at FROM event WHERE conversation_id = %s AND kind = 'opted_out' ORDER BY id DESC LIMIT 1",
        (conversation_id,),
    ).fetchone()
    conn.execute("DELETE FROM opt_out WHERE scope_key = ANY(%s)", (keys,))
    jobs.cancel(conn, conversation_id, ("opt_out_send", "opt_out_retry"))
    conn.execute(
        """UPDATE tms_write SET state = 'cancelled', error_code = 'stop_undone', settled_at = %s, lease_until = NULL
           WHERE conversation_id = %s AND op = 'opt_out' AND state IN ('prepared', 'sending', 'unknown')""",
        (now, conversation_id),
    )
    conn.execute(
        """INSERT INTO stop_undo (id, conversation_id, tenant_ref, awb, mode, manager, reason, stop_at, stopped_by,
             undone_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (uuid4(), conversation_id, conv["tenant_ref"], conv["awb"], conv["mode"], by, reason,
         stopped and stopped["at"], stopped and stopped["actor"], now),
    )  # fmt: skip
    conn.execute(
        "UPDATE conversation SET suppressed = false, owner = %s, owner_epoch = owner_epoch + 1 WHERE id = %s",
        (by, conversation_id),
    )
    events.record(conn, "stop_undone", now, conversation_id, actor=by)
    handoffs.open(conn, conversation_id, "asked_human", now)
    handoffs.take(conn, conversation_id, by, now)
    return True


def change_owner(
    conn: Connection,
    conversation_id: UUID,
    owner: str,
    expected_epoch: int,
    now: datetime,
    closed: bool = False,
    happened: str | None = None,
    by: str = "operator",
) -> bool:
    """Takeover (owner 'human:<name>') or hand-back ('bot'). `closed`: the desk is done with it, and `happened` is what
    the operator says about the case. Only works if the epoch is what the caller saw, so
    one of two clicks wins. Any draft the bot is writing is dropped, because its epoch is now old."""
    changed = conn.execute(
        """UPDATE conversation SET owner = %s, owner_epoch = owner_epoch + 1
           WHERE id = %s AND owner_epoch = %s AND owner <> %s AND NOT suppressed AND stop_requested_at IS NULL""",
        (owner, conversation_id, expected_epoch, owner),
    ).rowcount
    if not changed:
        return False
    call = calls.current(conn, conversation_id)
    if call and call["state"] == "live" and call["answered_by"] != owner:
        calls.end(conn, conversation_id, "handover", now)
    _waiting_writes(conn, conversation_id, owner, expected_epoch + 1, now)
    if owner == "bot":
        handoffs.close(conn, conversation_id, now)
        conn.execute("UPDATE conversation SET draft = draft - 'wants_person' WHERE id = %s", (conversation_id,))
        more = {"happened": happened} if happened else {}
        events.record(conn, "closed" if closed else "handed_back", now, conversation_id, actor=by, **more)
    else:
        jobs.cancel(conn, conversation_id, ("reminder", "silent_handoff"))
        handoffs.take(conn, conversation_id, owner, now)
        events.record(conn, "taken_over", now, conversation_id, actor=owner)
    return True


def free_quiet(conn: Connection, conversation_id: UUID, now: datetime, since: datetime) -> bool:
    """The customer waits, and the operator who has the chat has done nothing since `since`. The case is free again, so
    that somebody else can take it. False if that is no longer so, or if nobody else could go on: during a call, a STOP
    pop-up, or after a STOP override."""
    conv = lock(conn, conversation_id)
    if conv["owner"] == "bot" or conv["suppressed"] or conv["stop_requested_at"] or conv["stop_override_by"]:
        return False
    if calls.current(conn, conversation_id) or not _operator_is_quiet(conn, conv, since):
        return False
    _free(conn, conv, now, "timer")
    return True


def free(conn: Connection, conversation_id: UUID, now: datetime, owner: str, by: str = "admin") -> bool:
    """`owner` lets the chat go, or may not use the desk any more, so it is free for somebody else. During a STOP pop-up and after a
    STOP override it stays: the first ends by itself, and in the second only a person may write."""
    conv = lock(conn, conversation_id)
    if conv["owner"] != owner or conv["suppressed"] or conv["stop_requested_at"] or conv["stop_override_by"]:
        return False
    _free(conn, conv, now, by)
    return True


def _free(conn: Connection, conv: dict, now: datetime, by: str) -> None:
    conversation_id, was, epoch = conv["id"], conv["owner"], conv["owner_epoch"] + 1
    conn.execute("UPDATE conversation SET owner = 'bot', owner_epoch = %s WHERE id = %s", (epoch, conversation_id))
    _waiting_writes(conn, conversation_id, "bot", epoch, now)
    handoffs.open(conn, conversation_id, "asked_human", now)
    handoffs.let_go(conn, conversation_id)
    events.record(conn, "freed", now, conversation_id, actor=by, had=was[:80])


def maybe_stop(conn: Connection, conv: dict) -> bool:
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


def _operator_is_quiet(conn: Connection, conv: dict, since: datetime) -> bool:
    """Has the customer waited since then, with nothing done by the operator in between? That they opened the chat is
    not enough."""
    row = conn.execute(
        f"""SELECT {WAITS_SINCE} AS asked,
                  (SELECT max(e.at) FROM event e WHERE e.conversation_id = c.id AND e.actor = %(who)s
                     AND e.kind <> 'chat_opened') AS did
            FROM conversation c WHERE c.id = %(id)s""",
        {"id": conv["id"], "who": conv["owner"]},
    ).fetchone()
    return row["asked"] is not None and row["asked"] <= since and (row["did"] is None or row["did"] <= since)


def _waiting_writes(conn: Connection, conversation_id: UUID, owner: str, epoch: int, now: datetime) -> None:
    """A change that is saved but was never sent. The bot goes on with one that an operator made. A person who takes
    the chat decides again, so it is dropped at once: the desk's card says so, and a new booking is possible."""
    if owner == "bot":
        conn.execute(
            "UPDATE tms_write SET owner_epoch = %s WHERE conversation_id = %s AND state = 'prepared' AND op <> 'opt_out'",
            (epoch, conversation_id),
        )
        return
    dropped = conn.execute(
        """UPDATE tms_write SET state = 'cancelled', error_code = 'taken_over', settled_at = %s, lease_until = NULL
           WHERE conversation_id = %s AND state = 'prepared' AND op <> 'opt_out' RETURNING op, proposal_id""",
        (now, conversation_id),
    ).fetchall()
    for w in dropped:
        conn.execute("UPDATE proposal SET status = 'void' WHERE id = %s", (w["proposal_id"],))
        events.record(
            conn, "write_result", now, conversation_id, actor=owner, op=w["op"], state="refused", code="taken_over"
        )
    if dropped:
        jobs.cancel(conn, conversation_id, ("recover_write",))
        phase = "NEEDS_DESK" if handoffs.reasons(conn, conversation_id) else "COLLECTING"
        conn.execute(
            "UPDATE conversation SET phase = %s, current_proposal_id = NULL WHERE id = %s AND phase = 'WRITING'",
            (phase, conversation_id),
        )


def override_switch(conn: Connection) -> dict | None:
    """The newest setting: allowed, changed_by and changed_at. None if no manager ever touched it."""
    return conn.execute("SELECT * FROM override_switch ORDER BY id DESC LIMIT 1").fetchone()


def override_allowed(conn: Connection) -> bool:
    """May an operator keep chatting after a STOP? Off until a manager switches it on."""
    row = override_switch(conn)
    return bool(row and row["allowed"])


def allow_override(conn: Connection, allowed: bool, by: str, now: datetime) -> None:
    conn.execute(
        "INSERT INTO override_switch (allowed, changed_by, changed_at) VALUES (%s, %s, %s)",
        (allowed, by, now),
    )


def request_stop(conn: Connection, conversation_id: UUID, now: datetime, popup_s: float) -> bool:
    """STOP while a person runs the chat, and overriding is allowed: opens the pop-up, blocks sending and starts
    the timer. If it is not allowed, the caller opts the customer out instead."""
    changed = conn.execute(
        """UPDATE conversation SET stop_requested_at = %s, stop_override_by = NULL, stop_override_at = NULL
           WHERE id = %s AND owner <> 'bot' AND NOT suppressed AND stop_requested_at IS NULL""",
        (now, conversation_id),
    ).rowcount
    if changed:
        jobs.schedule(conn, "stop_popup", now + timedelta(seconds=popup_s), conversation_id, priority=0)
        events.record(conn, "stop_requested", now, conversation_id, actor="customer")
        calls.end(conn, conversation_id, "stop", now)
    return bool(changed)


def override_stop(
    conn: Connection, conversation_id: UUID, by: str, now: datetime, seen: int | None = None
) -> bool:
    """The operator who runs the chat keeps chatting. False if the pop-up is gone, it is not their chat, or
    managers do not allow it. Also if the customer has written more than the operator has `seen`: a second STOP
    must never go under in an answer to the first.
    Always adds a row to the managers' override report, in the same transaction. The bot may no longer write to
    this person at all, so their other open chats go to the desk."""
    conv = lock(conn, conversation_id, person=True)
    if conv["suppressed"] or conv["stop_requested_at"] is None or conv["owner"] != by:
        return False
    if not override_allowed(conn) or wrote_after(conn, conversation_id, seen):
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
    for other in _same_person(conn, conversation_id):
        if other["owner"] == "bot" and other["phase"] not in SETTLED:
            _only_people_may_write(conn, other["id"], now)
    return True


def wrote_after(conn: Connection, conversation_id: UUID, seen: int | None) -> bool:
    """Has the customer written since message `seen`, the newest one on the operator's page?"""
    return seen is not None and bool(conn.execute(
        "SELECT 1 FROM message WHERE conversation_id = %s AND sender = 'customer' AND seq > %s",
        (conversation_id, seen),
    ).fetchone())  # fmt: skip


def may_talk(conn: Connection, conv: dict) -> bool:
    """May a person speak with this customer? The same STOP rules as for a message from a person."""
    if conv["suppressed"] or conv["stop_requested_at"] or stop_waits_elsewhere(conn, conv["id"]):
        return False
    return override_allowed(conn) or not overridden_by(conn, conv["id"])


def start_call(conn: Connection, conversation_id: UUID, offer: str, now: datetime) -> UUID | None:
    """The customer rings the desk. None if a STOP stands in the way. The chat goes on as before until somebody
    answers, so a tap by mistake costs nothing."""
    if not may_talk(conn, lock(conn, conversation_id)):
        return None
    calls.end(conn, conversation_id, "customer", now, actor="customer")  # their page was opened again
    call_id = calls.ring(conn, conversation_id, offer, now)
    jobs.schedule(conn, "call_watch", now + calls.WATCH, conversation_id, priority=1)
    return call_id


def answer_call(
    conn: Connection, conversation_id: UUID, call_id: UUID, answer: str, by: str, now: datetime
) -> bool:
    """An operator picks up, which also gives them the chat. False if it stopped ringing, somebody else was
    first or has the chat, or a STOP stands in the way."""
    conv, call = lock(conn, conversation_id), calls.current(conn, conversation_id)
    if call is None or call["id"] != call_id or call["state"] != "ringing" or not may_talk(conn, conv):
        return False
    if conv["owner"] not in ("bot", by) or conv["stop_override_by"] not in (None, by):
        return False
    if conv["owner"] == "bot":
        _wants_a_person(conn, conv, now)
        change_owner(conn, conversation_id, by, conv["owner_epoch"], now)
    calls.connect(conn, call, answer, by, now)
    return True


def watch_call(conn: Connection, conversation_id: UUID, now: datetime) -> str | None:
    """Ends a call nobody answered, or one with a page gone. Returns why it ended, 'open' while it goes on, or
    None if there is none. A missed call goes to the desk, so somebody writes back."""
    conv, call = lock(conn, conversation_id), calls.current(conn, conversation_id)
    if call is None:
        return None
    why = calls.over(call, now)
    if why:
        calls.end(conn, conversation_id, why, now)
    if why == "missed" and conv["phase"] == "WRITING":
        remember_person(conn, conv)
    elif why == "missed":
        _wants_a_person(conn, conv, now)
    return why or "open"


def _wants_a_person(conn: Connection, conv: dict, now: datetime) -> None:
    handoffs.open(conn, conv["id"], "asked_human", now)


def remember_person(conn: Connection, conv: dict, reason: str = "asked_human", about: str | None = None) -> None:
    """A person is needed, but a change is still being confirmed and its result would close the case. Kept in the draft
    until the result is known. Something serious is never replaced by a plain wish for a person."""
    kept = conv["draft"].get("wants_person")
    if not (kept and kept["reason"] == "serious"):
        update(conn, conv["id"], draft=conv["draft"] | {"wants_person": {"reason": reason, "about": about}})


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
            handoffs.open(conn, conversation_id, "write_rejected", now, solved="write_unknown")
        return
    _remember(conn, conversation_id, op, result)
    phase, outcome = {"reattempt": ("BOOKED", "booked"), "rto": ("RETURNING", "returned")}.get(
        op, ("SLOT_OFFERED", None)
    )
    conv = conn.execute(
        """UPDATE conversation SET phase = CASE WHEN suppressed THEN phase ELSE %s END,
             desk_reason = CASE WHEN owner = 'bot' AND draft ? 'wants_person' THEN desk_reason END,
             outcome = coalesce(%s, outcome), resolved_at = CASE WHEN %s::text IS NULL THEN resolved_at ELSE %s END
           WHERE id = %s RETURNING owner, outcome, suppressed, draft""",
        (phase, outcome, outcome, now, conversation_id),
    ).fetchone()
    if outcome:
        jobs.cancel(conn, conversation_id, ("reminder", "silent_handoff"))
        if not (conv["owner"] == "bot" and conv["draft"].get("wants_person")):  # who asked for a person still waits
            handoffs.close(conn, conversation_id, now)
    elif conv["owner"] != "bot" and not conv["outcome"] and not conv["suppressed"]:
        # The bot asks for a slot next. A person may forget, so the case stays open until one is booked
        handoffs.open(conn, conversation_id, "fixed_no_slot", now, solved="all")


def _remember(conn: Connection, conversation_id: UUID, op: str, result: WriteResult) -> None:
    """Keeps our copy of the shipment in step with a write, so the bot, the customer's page and the desk are right
    without a new read, whoever made the change."""
    row = conn.execute(
        """SELECT w.body, c.shipment, e.address FROM tms_write w JOIN conversation c ON c.id = %s
           JOIN ndr_event e ON e.id = c.ndr_event_id WHERE w.id = %s""",
        (conversation_id, result.write_id),
    ).fetchone()
    if row is None:
        return
    ship = row["shipment"] or {}
    changes = {
        "reattempt": {"status": "REATTEMPT_SCHEDULED", "next_attempt": row["body"]},
        "rto": {"status": "RTO_CONFIRMED"},
        "payment_mode": {"payment_mode": "PREPAID_PENDING", "payment_link": result.payment_link},
        "address": {"address": (ship.get("address") or row["address"] or {}) | row["body"]},
    }[op]
    update(conn, conversation_id, shipment=ship | changes)
