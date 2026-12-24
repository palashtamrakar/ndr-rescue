"""A fake courier. Keeps shipments in memory and saves the same rows as the real one.

Tests can change what happens next with `next_results`, for example:
    ctx.courier.next_results = [WriteResult("unknown"), WriteResult("rejected", "BAD_PINCODE")]
or make reads fail with `ctx.courier.down = True`. An unknown write can be finished with `settle(write_id)`.
"""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter
from psycopg.types.json import Jsonb

from core import conversations, dates, events
from core.types import CourierDown, Ndr, PincodeResult, Shipment, TimelineEntry, WriteResult

CODES = {"reattempt": "REATTEMPT_SCHEDULED", "address": "ADDRESS_UPDATED", "payment_mode": "PAYMENT_LINK_SENT",
         "rto": "RTO_CONFIRMED", "opt_out": "CUSTOMER_OPTED_OUT"}  # fmt: skip


class FakeCourier:
    def __init__(self, ctx):
        self.ctx = ctx
        self.ndrs: dict[str, Ndr] = {}
        self.shipments: dict[str, dict] = {}
        self.next_results: list[WriteResult] = []
        self.down = False
        self.writes: list[
            tuple[str, str, dict]
        ] = []  # awb, op, payload, for each write that reached the "TMS"

    def add(self, ndr: Ndr) -> None:
        self.ndrs[ndr.awb] = ndr
        self.shipments[ndr.awb] = {
            "awb": ndr.awb, "status": "NDR", "address": dict(ndr.address), "payment_mode": ndr.payment_mode,
            "opted_out": False, "cod_amount": ndr.cod_amount, "next_attempt": None, "payment_link": None,
            "timeline": [TimelineEntry(ndr.attempted_at, "DELIVERY_FAILED", ndr.reason_code)],
        }  # fmt: skip

    def _shipment(self, awb: str) -> dict:
        if awb not in self.shipments:
            with self.ctx.db.tx() as conn:
                e = conn.execute("SELECT * FROM ndr_event WHERE awb = %s LIMIT 1", (awb,)).fetchone()
            when = e["attempted_at"] if e else datetime.now(UTC)
            self.add(Ndr(e["ndr_id"] if e else "NDRFAKE", awb, (e or {}).get("reason_code") or "ADDRESS_ISSUE", when,
                         cod_amount=(e or {}).get("cod_amount") or 0, address=(e or {}).get("address") or {}))  # fmt: skip
        return self.shipments[awb]

    # ---- reads
    def get_ndr(self, tenant_ref, awb, deadline) -> Ndr | None:
        if self.down:
            raise CourierDown("fake")
        return self.ndrs.get(awb)

    def get_shipment(self, tenant_ref, awb, deadline, priority=1) -> Shipment:
        if self.down:
            raise CourierDown("fake")
        return Shipment(**self._shipment(awb), read_at=self.ctx.clock.now())

    def check_pincode(self, tenant_ref, pincode, deadline, conversation_id=None) -> PincodeResult:
        if self.down:
            raise CourierDown("fake")
        ok = len(pincode) == 6 and pincode.isdigit()
        return PincodeResult(valid=ok, serviceable=ok and not pincode.startswith("999"))

    # ---- writes
    def commit(self, proposal_id: UUID, confirmed_by: str, expected_epoch: int, deadline) -> WriteResult:
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            found = conn.execute(
                "SELECT conversation_id FROM proposal WHERE id = %s", (proposal_id,)
            ).fetchone()
            conv = conversations.lock(conn, found["conversation_id"])
            p = conn.execute("SELECT * FROM proposal WHERE id = %s", (proposal_id,)).fetchone()
            code = None
            if conv["suppressed"] or conv["owner_epoch"] != expected_epoch:
                code = "cancelled"
            elif p["status"] != "read_back" or conv["current_proposal_id"] != proposal_id:
                code = "not_current"
            elif p["op"] == "reattempt":
                day = date.fromisoformat(p["payload"]["date"])
                code = dates.check(day, p["payload"]["slot"], now, self.ctx.settings.slot_starts)
            if code:
                return WriteResult("refused", code)
            write_id = uuid4()
            conn.execute(
                "UPDATE proposal SET status = 'confirmed', confirmed_by = %s WHERE id = %s",
                (confirmed_by, proposal_id),
            )
            conn.execute(
                """INSERT INTO tms_write (id, tenant_ref, conversation_id, proposal_id, awb, op, revision, idem_key,
                     body, state, attempts, owner_epoch, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, (SELECT count(*) + 1 FROM tms_write WHERE tenant_ref = %s
                     AND awb = %s AND op = %s), %s, %s, 'sending', 1, %s, %s)""",
                (write_id, conv["tenant_ref"], conv["id"], proposal_id, conv["awb"], p["op"], conv["tenant_ref"],
                 conv["awb"], p["op"], uuid4(), Jsonb(p["payload"]), expected_epoch, now),
            )  # fmt: skip
            conversations.update(conn, conv["id"], phase="WRITING")
            events.record(conn, "write_prepared", now, conv["id"], actor=confirmed_by, op=p["op"])
        result = self.next_results.pop(0) if self.next_results else WriteResult("succeeded")
        return self._settle(write_id, result)

    def settle(self, write_id: UUID, result: WriteResult | None = None) -> WriteResult:
        """Finishes a write that was left unknown, and tells the chat, like the real recovery job."""
        done = self._settle(write_id, result or WriteResult("succeeded"))
        with self.ctx.db.tx() as conn:
            cid = conn.execute("SELECT conversation_id FROM tms_write WHERE id = %s", (write_id,)).fetchone()
        self.ctx.chat.on_write_settled(cid["conversation_id"], done)
        return done

    def _settle(self, write_id: UUID, result: WriteResult) -> WriteResult:
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            w = conn.execute("SELECT * FROM tms_write WHERE id = %s", (write_id,)).fetchone()
            link = None
            if result.state == "succeeded":
                link = self._apply(w["awb"], w["op"], w["body"], now)
            result = WriteResult(result.state, result.code, link, write_id)
            state = "needs_human" if result.code == "mismatch" else result.state
            conn.execute(
                "UPDATE tms_write SET state = %s, error_code = %s, proof = %s, settled_at = %s WHERE id = %s",
                (state, result.code, "response" if result.state == "succeeded" else None,
                 None if result.state == "unknown" else now, write_id),
            )  # fmt: skip
            if result.state in ("succeeded", "rejected") and w["proposal_id"]:
                status = "committed" if result.state == "succeeded" else "void"
                conn.execute("UPDATE proposal SET status = %s WHERE id = %s", (status, w["proposal_id"]))
            conversations.apply_write(conn, w["conversation_id"], w["op"], result, now)
            events.record(conn, "write_result", now, w["conversation_id"], actor="tms", op=w["op"],
                          state=result.state, code=result.code)  # fmt: skip
        return result

    def _apply(self, awb: str, op: str, body: dict, now: datetime) -> str | None:
        s, detail = self._shipment(awb), ""
        self.writes.append((awb, op, body))
        if op == "reattempt":
            s["status"], s["next_attempt"], detail = (
                "REATTEMPT_SCHEDULED",
                dict(body),
                f"{body['date']} {body['slot']}",
            )
        elif op == "address":
            s["address"] = {**s["address"], **body}
        elif op == "payment_mode":
            s["payment_mode"], s["payment_link"] = "PREPAID_PENDING", f"https://pay.dellivery.example/{awb}"
        elif op == "rto":
            s["status"], detail = "RTO_CONFIRMED", body["reason"]
        elif op == "opt_out":
            s["opted_out"] = True
        s["timeline"].append(TimelineEntry(now, CODES[op], detail))
        return s["payment_link"]

    def send_opt_out(self, conversation_id: UUID, deadline) -> WriteResult:
        now, write_id = self.ctx.clock.now(), uuid4()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, conversation_id)
            done = conn.execute(
                """SELECT id FROM tms_write WHERE tenant_ref = %s AND awb = %s AND op = 'opt_out'
                   AND state = 'succeeded'""",
                (conv["tenant_ref"], conv["awb"]),
            ).fetchone()
            if done:
                return WriteResult("succeeded", None, None, done["id"])
            conn.execute(
                """INSERT INTO tms_write (id, tenant_ref, conversation_id, awb, op, revision, idem_key, body, state,
                     attempts, owner_epoch, created_at) VALUES (%s, %s, %s, %s, 'opt_out', (SELECT count(*) + 1
                     FROM tms_write WHERE tenant_ref = %s AND awb = %s AND op = 'opt_out'), %s, '{}', 'sending', 1, %s, %s)""",
                (write_id, conv["tenant_ref"], conversation_id, conv["awb"], conv["tenant_ref"], conv["awb"], uuid4(),
                 conv["owner_epoch"], now),
            )  # fmt: skip
        return self._settle(
            write_id, self.next_results.pop(0) if self.next_results else WriteResult("succeeded")
        )

    def recheck(self, write_id: UUID, by: str, deadline) -> WriteResult:
        """Finishes a `mismatch` write: done, or whatever the test put in next_results."""
        if self.down:
            return WriteResult("unknown", "no_read", None, write_id)
        result = self.next_results.pop(0) if self.next_results else WriteResult("succeeded")
        return (
            self.settle(write_id, result) if result.state == "succeeded" else self._settle(write_id, result)
        )

    def router(self) -> APIRouter:
        return APIRouter()

    def job_handlers(self) -> dict:
        return {"opt_out_send": lambda job: self.send_opt_out(job["conversation_id"], 0) and None}


def build(ctx) -> FakeCourier:
    return FakeCourier(ctx)
