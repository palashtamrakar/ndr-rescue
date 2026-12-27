"""Writes to the TMS without duplicates. See docs/system-design.md, section 9.

The life of one row in tms_write:

    prepared -> sending -> succeeded | rejected | needs_human
        |          |
        |          +-> unknown -> (recover_write) -> succeeded | rejected | needs_human
        +-> cancelled      nothing was sent: a STOP, a takeover or our own check came first

- `prepared` is saved, with its random key, before anything is sent. It also reserves the shipment: the database
  allows one unsettled write for each.
- `sending` is saved just before each try. So after a crash, `prepared` means "never sent" and `sending` means
  "maybe sent".
- The recovery job is saved in the same transaction as the row, so a crash at any point is picked up.
"""

import logging
import random
import time
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from core import conversations, dates, events, handoffs, jobs
from core.types import OPEN_WRITES, CourierDown, NotFound, PincodeResult, Shipment, WriteResult
from courier import wire
from courier.client import CALL_S, Client, Reply
from courier.limiter import Limiter

log = logging.getLogger("courier")

TRIES = 3
LIMITED_TRIES = 3  # a 429 did nothing, so it does not use up a try
SETTLE_S = 0.5  # kept free for saving the result
JOB_S = 20.0  # how long one run of a recovery job may take. The job runner allows 90 s
LEASE_SPARE_S = 10.0
FIRST_RETRY = timedelta(seconds=15)
GIVE_UP = timedelta(minutes=10)
MAY_ARRIVE = timedelta(minutes=2)  # our last try could still reach the TMS in this time
OPT_OUT_EVERY = timedelta(minutes=5)
OURS = ("prepared", "sending", "unknown")  # still for this file to finish. needs_human belongs to a person
STOPPED = "stopped"


class Writes:
    def __init__(self, ctx, client: Client, limiter: Limiter):
        self.ctx, self.client, self.limiter = ctx, client, limiter
        self._pincodes: dict[tuple[str, str], tuple[datetime, PincodeResult]] = {}

    # ---- the two entry points
    def commit(
        self, proposal_id: UUID, confirmed_by: str, expected_epoch: int, deadline: float
    ) -> WriteResult:
        with self.ctx.db.tx() as conn:
            got = self._prepare(conn, proposal_id, confirmed_by, expected_epoch, deadline)
        if isinstance(got, WriteResult):
            return got
        write, phase = got
        return self._guarded(write, lambda: self._run(write, deadline, TRIES, phase))

    def send_opt_out(self, conversation_id: UUID, deadline: float) -> WriteResult:
        """Tells the TMS about a STOP. The caller has already silenced the chat. Always tries at least once."""
        deadline = max(deadline, time.monotonic() + CALL_S + SETTLE_S + 1)
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, conversation_id)
            self._lock_shipment(conn, conv["tenant_ref"], conv["awb"])
            if not conv["suppressed"] and conversations.stop_undone(conn, conv):  # taken back a moment ago
                return WriteResult("refused", "stop_undone")
            write = conn.execute(
                """SELECT * FROM tms_write WHERE tenant_ref = %s AND awb = %s AND op = 'opt_out'
                   ORDER BY revision DESC LIMIT 1""",
                (conv["tenant_ref"], conv["awb"]),
            ).fetchone()
            if write and write["state"] == "succeeded":
                self._opt_out_confirmed(conn, conv, now)
                return self._result(write)
            if write and write["state"] in OURS:  # the same STOP again: the same key again
                if write["lease_until"] and write["lease_until"] > now:
                    return self._result(write)
                conn.execute(
                    "UPDATE tms_write SET lease_until = %s WHERE id = %s",
                    (self._lease_end(deadline), write["id"]),
                )
            else:
                write = self._insert(conn, conv, None, "opt_out", {}, conv["owner_epoch"], "bot", deadline)
        return self._guarded(write, lambda: self._send(write, deadline, TRIES))

    def opt_out_job(self, job: dict) -> None:
        """opt_out_send: core saved it together with the STOP. No call if the TMS has already confirmed."""
        self.send_opt_out(job["conversation_id"], time.monotonic() + JOB_S)

    def recheck(self, write_id: UUID, by: str, deadline: float) -> WriteResult:
        """An operator asks again about a write left at needs_human. Reads the shipment: if our change is there,
        it is saved as done. If not, it is dropped, and a new booking may be made. Never sends anything."""
        with self.ctx.db.tx() as conn:
            row = conn.execute("SELECT * FROM tms_write WHERE id = %s", (write_id,)).fetchone()
        if row is None or row["state"] != "needs_human":
            return self._result(row) if row else WriteResult("refused", "not_current")
        now = self.ctx.clock.now()
        if now - row["settled_at"] < MAY_ARRIVE:
            return WriteResult("unknown", "too_soon", None, write_id)
        seen, shipment = self._look(row, deadline)
        if seen == "unread":
            return WriteResult("unknown", "no_read", None, write_id)
        with self.ctx.db.tx() as conn:
            conversations.lock(conn, row["conversation_id"])
            # If we die right after this, the start-up check finds the row and hands it to a person again
            if not conn.execute(
                "UPDATE tms_write SET state = 'unknown' WHERE id = %s AND state = 'needs_human'", (write_id,)
            ).rowcount:
                return WriteResult("unknown", "in_progress", None, write_id)
            events.record(conn, "operator_action", now, row["conversation_id"], actor=by, action="recheck",
                          op=row["op"], found=seen, key=self._tail(row))  # fmt: skip
        if seen != "yes":
            return self._settle(row, "rejected", "not_done")
        result = self._settle(row, "succeeded", proof="read_back", reply=shipment)
        self.ctx.chat.on_write_settled(row["conversation_id"], result)
        return result

    def _guarded(self, write: dict, work) -> WriteResult:
        """A write never raises. If something breaks half way, the truth is that we do not know the result."""
        try:
            return work()
        except Exception:
            log.exception("a %s write stopped half way", write["op"])
            return WriteResult("unknown", None, None, write["id"])

    # ---- step 1 and 2: check what we know ourselves, then save before sending
    def _prepare(
        self, conn: Connection, proposal_id: UUID, confirmed_by: str, epoch: int, deadline: float
    ) -> WriteResult | tuple[dict, str]:
        found = conn.execute("SELECT conversation_id FROM proposal WHERE id = %s", (proposal_id,)).fetchone()
        if found is None:
            return WriteResult("refused", "not_current")
        conv = conversations.lock(conn, found["conversation_id"])
        p = conn.execute("SELECT * FROM proposal WHERE id = %s", (proposal_id,)).fetchone()
        old = conn.execute("SELECT * FROM tms_write WHERE proposal_id = %s", (proposal_id,)).fetchone()
        if old and old["state"] in OURS:
            return WriteResult("unknown", "in_progress", None, old["id"])
        if self._changed_hands(conv, epoch):
            return WriteResult("refused", "cancelled")
        if p["status"] != "read_back" or conv["current_proposal_id"] != p["id"]:
            return WriteResult("refused", "not_current")
        if code := self._broken_rule(p["op"], p["payload"]):
            return WriteResult("refused", code)
        self._lock_shipment(conn, conv["tenant_ref"], conv["awb"])
        if conn.execute(
            """SELECT 1 FROM tms_write WHERE tenant_ref = %s AND awb = %s AND op <> 'opt_out'
               AND state = ANY(%s)""",
            (conv["tenant_ref"], conv["awb"], list(OPEN_WRITES)),
        ).fetchone():
            return WriteResult("refused", "write_open")
        conn.execute(
            "UPDATE proposal SET status = 'confirmed', confirmed_by = %s WHERE id = %s",
            (confirmed_by, p["id"]),
        )
        body = wire.write_body(p["op"], p["payload"])
        write = self._insert(conn, conv, p["id"], p["op"], body, epoch, confirmed_by, deadline)
        conversations.update(conn, conv["id"], phase="WRITING")
        return write, conv["phase"]

    def _changed_hands(self, conv: dict, epoch: int) -> bool:
        return conv["suppressed"] or conv["stop_requested_at"] is not None or conv["owner_epoch"] != epoch

    def _broken_rule(self, op: str, payload: dict) -> str | None:
        """The rules that need no TMS call. The TMS itself accepts a started slot and a missing landmark."""
        filled = all(
            isinstance(payload.get(k), str) and payload[k].strip()
            for k in wire.FIELDS[op]
            if (op, k) != ("address", "landmark")
        )
        if not filled:
            return "bad_payload"
        if op == "reattempt":
            try:
                day = date.fromisoformat(payload["date"])
            except ValueError:
                return "bad_payload"
            if day.isoformat() != payload["date"]:  # 20261224 is a date too, but the reply would not match it
                return "bad_payload"
            return dates.check(day, payload["slot"], self.ctx.clock.now(), self.ctx.settings.slot_starts)
        if op == "address" and not str(payload.get("landmark") or "").strip():
            return "no_landmark"
        if op == "payment_mode" and payload["mode"] != "prepaid":
            return "bad_payload"
        if op == "rto" and payload["reason"] not in wire.RETURN_REASONS:
            return "bad_payload"
        return None

    def _lock_shipment(self, conn: Connection, tenant_ref: str, awb: str) -> None:
        """Two chats about the same shipment take turns to save a write. Taken after the chat's own lock."""
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 7262))", (f"{tenant_ref}:{awb}",))

    def _insert(
        self,
        conn: Connection,
        conv: dict,
        proposal_id: UUID | None,
        op: str,
        body: dict,
        epoch: int,
        actor: str,
        deadline: float,
    ) -> dict:
        now, lease_end = self.ctx.clock.now(), self._lease_end(deadline)
        write = conn.execute(
            """INSERT INTO tms_write (id, tenant_ref, conversation_id, proposal_id, awb, op, revision, idem_key,
                 body, state, owner_epoch, lease_until, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, (SELECT coalesce(max(revision), 0) + 1 FROM tms_write
                 WHERE tenant_ref = %s AND awb = %s AND op = %s), %s, %s, 'prepared', %s, %s, %s) RETURNING *""",
            (uuid4(), conv["tenant_ref"], conv["id"], proposal_id, conv["awb"], op, conv["tenant_ref"], conv["awb"],
             op, uuid4(), Jsonb(body), epoch, lease_end, now),
        ).fetchone()  # fmt: skip
        self._schedule(conn, write, lease_end)  # if we die before the end, this finds the write
        detail = {k: body[k] for k in ("date", "slot", "reason", "mode") if k in body}
        events.record(conn, "write_prepared", now, conv["id"], actor=actor, op=op, key=self._tail(write),
                      revision=write["revision"], **detail)  # fmt: skip
        return write

    # ---- step 3: look at the shipment, then send
    def _run(self, write: dict, deadline: float, tries: int, phase: str | None = None) -> WriteResult:
        """For a write that was never sent. `phase` is where the chat goes back to if we do not send it."""
        try:
            code, shipment = self._check(write, deadline - CALL_S - SETTLE_S)
        except NotFound as e:
            return self._settle(write, "rejected", "UNAUTHORIZED" if e.args[0] == "key" else "NOT_FOUND")
        except CourierDown as e:
            return self._park(write, str(e))
        if code:
            return self._settle(write, "cancelled", code, phase=phase)
        return self._send(write, deadline, tries, shipment, phase)

    def _check(self, write: dict, deadline: float) -> tuple[str | None, Shipment]:
        """The checks that need the TMS. Raises CourierDown if it cannot answer in time."""
        op, body = write["op"], write["body"]
        s = self.client.shipment(write["tenant_ref"], write["awb"], deadline)
        if s.opted_out:
            return wire.OPTED_OUT, s
        if any(e.code == wire.RETURNED for e in s.timeline) or s.status == wire.RETURNED:
            return "returned", s
        if s.status != wire.OPEN:
            return "already_booked" if s.status == wire.BOOKED else "ndr_closed", s
        if op == "payment_mode" and s.payment_mode != "COD":
            return "already_prepaid", s
        if op == "address":
            pin = self.check_pincode(write["tenant_ref"], body["pincode"], deadline, write["conversation_id"])
            if not (pin.valid and pin.serviceable):
                return wire.NOT_SERVICEABLE if pin.valid else wire.BAD_PINCODE, s
        return None, s

    def check_pincode(
        self, tenant_ref: str, pincode: str, deadline: float, conversation_id: UUID | None = None
    ) -> PincodeResult:
        """The answer is kept for 10 minutes, so the check before a write is usually free."""
        now, found = self.ctx.clock.now(), PincodeResult(valid=False, serviceable=False)
        if len(pincode) == 6 and pincode.isascii() and pincode.isdigit():
            kept = self._pincodes.get((tenant_ref, pincode))
            if kept and now - kept[0] < timedelta(minutes=10):
                found = kept[1]
            else:
                try:
                    parse = lambda d: wire.read_pincode(d, pincode)
                    found = self.client.read(tenant_ref, wire.pincode(pincode), None, parse, deadline, priority=1)
                except NotFound as e:
                    if e.args[0] == "key":
                        raise
                if len(self._pincodes) > 5000:
                    self._pincodes.clear()
                self._pincodes[tenant_ref, pincode] = (now, found)
        with self.ctx.db.tx() as conn:  # the pincode itself is part of an address, so it is left out
            events.record(conn, "pincode_checked", now, conversation_id, actor="tms", valid=found.valid,
                          served=found.serviceable)  # fmt: skip
        return found

    def _send(
        self,
        write: dict,
        deadline: float,
        tries: int,
        before: Shipment | None = None,
        phase: str | None = None,
    ) -> WriteResult:
        """Sends the saved body with the saved key, up to `tries` times. Every early exit leaves a true state."""
        op, awb, ref = write["op"], write["awb"], write["tenant_ref"]
        maybe_done = write["attempts"] > 0  # an earlier try may have worked
        why, sent, limited = None, 0, 0
        while sent < tries and limited < LIMITED_TRIES:
            urgent = maybe_done or op == "opt_out"
            latest = deadline - CALL_S - SETTLE_S
            if time.monotonic() > latest:
                break
            try:
                self.limiter.take(ref, 0 if urgent else 1, latest)
            except CourierDown as e:
                why = why or str(e)
                break
            stop = self._start_try(write, before, why)
            if stop == STOPPED:
                why = why or STOPPED
                break
            if stop:
                return self._settle(write, "cancelled", stop, phase=phase)
            reply = self.client.once(
                ref, "POST", wire.write_path(op, awb), body=write["body"], idem_key=str(write["idem_key"])
            )
            why = reply.code
            if reply.kind == "ok":
                proof = "same_key_replay" if maybe_done else "response"
                if wire.confirms(op, awb, write["body"], reply.data):
                    return self._settle(write, "succeeded", proof=proof, reply=reply.data)
                if op != "opt_out":
                    return self._settle(write, "needs_human", "mismatch", reply=reply.data)
                why = "mismatch"  # a STOP is repeated until the TMS says opted_out
            elif reply.kind == "refused":
                if op == "opt_out":
                    if reply.code == wire.OPTED_OUT:
                        return self._settle(write, "succeeded", proof="response")
                    break
                self._did_nothing(write)
                if maybe_done:  # the no may be about the retry, while an earlier try worked
                    return self._after_a_late_no(write, reply, deadline)
                return self._settle(write, "rejected", reply.code)
            elif reply.kind == "limited":
                self._did_nothing(write)
                limited += 1
                self.limiter.hold(ref, reply.wait)  # the next take() waits, if there is time
                continue
            sent += 1
            maybe_done = True
            if sent < tries:
                self.ctx.clock.sleep(random.uniform(0.5, 1) * 0.5 * sent)
        if maybe_done:
            seen, shipment = self._look(write, deadline)
            if seen == "yes":
                return self._settle(write, "succeeded", proof="read_back", reply=shipment)
        return self._park(write, why)

    def _start_try(self, write: dict, before: Shipment | None, why: str | None) -> str | None:
        """Saves that one more try is about to leave. Returns None if it may be sent, STOPPED if it must not be
        sent again, or the code that cancels a write that was never sent."""
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, write["conversation_id"])
            row = conn.execute("SELECT * FROM tms_write WHERE id = %s FOR UPDATE", (write["id"],)).fetchone()
            if row["state"] == "cancelled":
                return row["error_code"] or "cancelled"
            if row["state"] not in OURS:
                return STOPPED
            if row["op"] != "opt_out":
                rule = self._broken_rule(row["op"], row["body"])
                if row["state"] == "prepared":
                    if self._changed_hands(conv, row["owner_epoch"]):
                        return "cancelled"
                    if rule:
                        return rule
                elif conv["suppressed"] or conv["stop_requested_at"] or rule:
                    return STOPPED  # already sent once: from now on we only look
            write["unsure_at"] = row["unsure_at"]
            conn.execute(
                """UPDATE tms_write SET state = 'sending', attempts = attempts + 1, unsure_at = %s,
                     baseline = coalesce(baseline, %s) WHERE id = %s""",
                (now, Jsonb(wire.keep_timeline(before)) if before else None, row["id"]),
            )
            events.record(conn, "write_attempt", now, conv["id"], op=row["op"], key=self._tail(row),
                          attempt=row["attempts"] + 1, after=why)  # fmt: skip
        return None

    def _did_nothing(self, write: dict) -> None:
        """The TMS refused this try, so only the one before it may still arrive."""
        with self.ctx.db.tx() as conn:
            conn.execute("UPDATE tms_write SET unsure_at = %s WHERE id = %s", (write["unsure_at"], write["id"]))

    # ---- step 4: when the reply does not settle it
    def _look(self, write: dict, deadline: float) -> tuple[str, Shipment | None]:
        """Reads the shipment back: yes, no or other, as wire.landed says, or `unread`."""
        try:
            s = self.client.shipment(write["tenant_ref"], write["awb"], deadline - SETTLE_S, priority=0)
        except CourierDown, NotFound:
            return "unread", None
        with self.ctx.db.tx() as conn:  # the baseline was saved with the first try, after `write` was read
            row = conn.execute("SELECT * FROM tms_write WHERE id = %s", (write["id"],)).fetchone()
        return wire.landed(row["op"], row["body"], s, row["baseline"]), s

    def _after_a_late_no(self, write: dict, reply: Reply, deadline: float) -> WriteResult:
        seen, shipment = self._look(write, deadline)
        if seen == "yes":
            return self._settle(write, "succeeded", proof="read_back", reply=shipment)
        # This no is about the retry. An earlier try without an answer may still be on its way to the TMS, so "nothing
        # was changed" would be a guess for as long as it can arrive
        late = write["unsure_at"] and self.ctx.clock.now() - write["unsure_at"] < MAY_ARRIVE
        if seen == "unread" or late and reply.code not in wire.ALWAYS_NO:
            return self._park(write, reply.code)
        return self._settle(write, "rejected", reply.code)

    def _park(self, write: dict, why: str | None) -> WriteResult:
        """Not settled: the job goes on with the same key. A write that was never sent stays `prepared`."""
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, write["conversation_id"])
            row = conn.execute("SELECT * FROM tms_write WHERE id = %s FOR UPDATE", (write["id"],)).fetchone()
            if row["state"] not in OURS:
                return self._result(row)
            conn.execute(
                """UPDATE tms_write SET state = CASE WHEN state = 'prepared' THEN state ELSE 'unknown' END,
                     error_code = %s, lease_until = NULL WHERE id = %s""",
                (why or "no_time", row["id"]),
            )
            conn.execute(  # moves the waiting job. If the job itself is running us, it sets its own next time
                "UPDATE job SET run_at = %s WHERE write_id = %s AND state = 'waiting'",
                (now + FIRST_RETRY, row["id"]),
            )
            result = WriteResult("unknown", None, None, row["id"])
            conversations.apply_write(conn, conv["id"], row["op"], result, now)
            if row["error_code"] is None:  # the first time only
                events.record(conn, "write_result", now, conv["id"], actor="tms", op=row["op"], state="unknown",
                              code=why, key=self._tail(row), attempts=row["attempts"])  # fmt: skip
        return result

    # ---- step 5: settle, in one transaction
    def _settle(
        self,
        write: dict,
        state: str,
        code: str | None = None,
        proof: str | None = None,
        reply: dict | Shipment | None = None,
        phase: str | None = None,
    ) -> WriteResult:
        now, stopped = self.ctx.clock.now(), code == wire.OPTED_OUT
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, write["conversation_id"], person=stopped)
            row = conn.execute("SELECT * FROM tms_write WHERE id = %s FOR UPDATE", (write["id"],)).fetchone()
            if row["state"] in OURS:
                row = conn.execute(
                    """UPDATE tms_write SET state = %s, error_code = %s, proof = %s, response = %s, settled_at = %s,
                         lease_until = NULL WHERE id = %s RETURNING *""",
                    (state, code, proof, Jsonb(wire.keep_reply(reply)) if reply else None, now, row["id"]),
                ).fetchone()  # fmt: skip
            elif row["state"] != "cancelled":  # someone else settled it first
                return self._result(row)
            result = self._result(row)
            # needs_human keeps its proposal, so no second booking can start while the first is unclear
            status = {"succeeded": "committed", "rejected": "void", "cancelled": "void"}.get(row["state"])
            if status:
                conn.execute(
                    "UPDATE proposal SET status = %s WHERE id = %s AND status = 'confirmed'",
                    (status, row["proposal_id"]),
                )
            if row["op"] != "opt_out":
                jobs.cancel(conn, conv["id"], ("recover_write",))
            else:
                jobs.cancel(conn, conv["id"], ("opt_out_retry",))
                if row["state"] == "succeeded":
                    self._opt_out_confirmed(conn, conv, now)
            conversations.apply_write(conn, conv["id"], row["op"], result, now)
            if row["state"] == "cancelled" and conv["phase"] == "WRITING":
                back = phase or ("NEEDS_DESK" if conv["desk_reason"] else "COLLECTING")
                conversations.update(conn, conv["id"], phase=back)
            if row["error_code"] == "gave_up":
                handoffs.open(conn, conv["id"], "write_unknown", now)
            events.record(conn, "write_result", now, conv["id"], actor="tms" if row["attempts"] else "bot",
                          op=row["op"], state=result.state, code=result.code, proof=proof, key=self._tail(row),
                          attempts=row["attempts"])  # fmt: skip
            if row["error_code"] == wire.OPTED_OUT and row["op"] != "opt_out":
                self._silence(conn, conv["id"], now)
        if row["state"] == "needs_human":
            log.error("ALERT a %s write needs a person: %s, write %s", row["op"], code, row["id"])
        return result

    def _silence(self, conn: Connection, conversation_id: UUID, now: datetime) -> None:
        """The TMS knows an opt-out that we did not."""
        conversations.suppress(conn, conversation_id, "tms", now, self.ctx.settings.opt_out_scope)
        self._opt_out_confirmed(conn, conversations.get(conn, conversation_id), now)

    def _opt_out_confirmed(self, conn: Connection, conv: dict, now: datetime) -> None:
        phone = conversations.ndr_of(conn, conv["id"])["phone_hash"]
        scope = self.ctx.settings.opt_out_scope
        key = conversations.scope_key(conv["tenant_ref"], conv["awb"], conv["mode"], phone, scope)
        conn.execute(
            "UPDATE opt_out SET tms_confirmed_at = %s WHERE scope_key = %s AND tms_confirmed_at IS NULL",
            (now, key),
        )

    def _result(self, row: dict) -> WriteResult:
        code = row["error_code"]
        if row["state"] == "succeeded":
            return WriteResult("succeeded", None, (row["response"] or {}).get("payment_link"), row["id"])
        if row["state"] == "rejected":
            return WriteResult("rejected", code, None, row["id"])
        if row["state"] == "cancelled" and code != "gave_up":
            return WriteResult("refused", code or "cancelled", None, row["id"])
        if row["state"] in OURS:  # error_code then holds only why the last try failed
            code = None
        return WriteResult("unknown", code, None, row["id"])

    def _tail(self, write: dict) -> str:
        return str(write["idem_key"])[-4:]

    # ---- step 6: the jobs
    def _lease_end(self, deadline: float) -> datetime:
        left = max(0.0, deadline - time.monotonic())
        return self.ctx.clock.now() + timedelta(seconds=left + LEASE_SPARE_S)

    def _schedule(self, conn: Connection, write: dict, at: datetime) -> None:
        kind = "opt_out_retry" if write["op"] == "opt_out" else "recover_write"
        jobs.schedule(conn, kind, at, write["conversation_id"], write["id"], write["tenant_ref"], priority=0)

    def _claim(self, write_id: UUID, deadline: float) -> tuple[str, dict]:
        """`mine` if this run may work on it, `busy` if a turn or another job still is, or `settled`."""
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            row = conn.execute("SELECT * FROM tms_write WHERE id = %s FOR UPDATE", (write_id,)).fetchone()
            if row["state"] not in OURS:
                return "settled", row
            if row["lease_until"] and row["lease_until"] > now:
                return "busy", row
            conn.execute(
                "UPDATE tms_write SET lease_until = %s WHERE id = %s", (self._lease_end(deadline), write_id)
            )
            return "mine", row

    def recover(self, job: dict) -> datetime | None:
        """recover_write: read the shipment first, then the same key. A person after 10 minutes."""
        deadline = time.monotonic() + JOB_S
        whose, write = self._claim(job["write_id"], deadline)
        if whose == "busy":
            return write["lease_until"]
        if whose == "settled":
            if job["tries"] > 1:  # an earlier run of this job died, so the chat may not know yet
                self.ctx.chat.on_write_settled(write["conversation_id"], self._result(write))
            return None
        result = self._guarded(write, lambda: self._recover(write, deadline))
        if self._state(write["id"]) in OURS:
            age = self.ctx.clock.now() - write["created_at"]
            if age < GIVE_UP:
                return self._next(write, min(timedelta(minutes=2), age + FIRST_RETRY), GIVE_UP - age)
            # Never sent: nothing can happen any more, so the shipment is free for a new write
            sent = self._state(write["id"]) != "prepared"
            result = self._settle(write, "needs_human" if sent else "cancelled", "gave_up")
        self.ctx.chat.on_write_settled(write["conversation_id"], result)
        return None

    def _recover(self, write: dict, deadline: float) -> WriteResult:
        if write["state"] == "prepared":
            return self._run(write, deadline, 1)
        seen, shipment = self._look(write, deadline)
        if seen == "unread":
            return self._park(write, "no_read")
        if seen == "yes":
            return self._settle(write, "succeeded", proof="read_back", reply=shipment)
        if shipment.opted_out:  # the TMS refuses every write after an opt-out, so ours cannot arrive any more
            return self._settle(write, "rejected", wire.OPTED_OUT)
        if seen == "other":  # someone else changed the shipment. Sending ours could book it twice
            return self._settle(write, "needs_human", "mismatch")
        return self._send(write, deadline, 1)

    def retry_opt_out(self, job: dict) -> datetime | None:
        """opt_out_retry: the same key until the TMS says opted_out. It never gives up."""
        deadline = time.monotonic() + JOB_S
        whose, write = self._claim(job["write_id"], deadline)
        if whose != "mine":
            return write["lease_until"] if whose == "busy" else None
        self._guarded(write, lambda: self._send(write, deadline, 1))
        if self._state(write["id"]) not in OURS:
            return None
        age = self.ctx.clock.now() - write["created_at"]
        wait = age + FIRST_RETRY
        return self._next(write, wait if wait <= timedelta(minutes=2) else OPT_OUT_EVERY)

    def _next(self, write: dict, wait: timedelta, at_most: timedelta | None = None) -> datetime:
        """When the job runs again. Clears the lease, in case the run broke and left it."""
        with self.ctx.db.tx() as conn:
            conn.execute("UPDATE tms_write SET lease_until = NULL WHERE id = %s", (write["id"],))
        return self.ctx.clock.now() + (min(wait, at_most) if at_most else wait)

    def _state(self, write_id: UUID) -> str:
        with self.ctx.db.tx() as conn:
            return conn.execute("SELECT state FROM tms_write WHERE id = %s", (write_id,)).fetchone()["state"]

    def pick_up(self, conn: Connection) -> int:
        """At start: every unsettled write gets a job, even if its job was lost."""
        rows = conn.execute(
            """SELECT w.* FROM tms_write w WHERE w.state = ANY(%s) AND NOT EXISTS
                 (SELECT 1 FROM job j WHERE j.write_id = w.id AND j.state IN ('waiting','running'))""",
            (list(OURS),),
        ).fetchall()
        now = self.ctx.clock.now()
        for w in rows:
            self._schedule(conn, w, max(now, w["lease_until"] or now))
        return len(rows)
