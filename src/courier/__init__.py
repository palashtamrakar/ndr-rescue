"""The Courier part: the only code that talks to the courier system (TMS).
Entry point: build(ctx). Contract: docs/system-design.md, sections 7 and 9.

client.py    one call, and the retries of a read
wire.py      the TMS's paths, field names and codes
limiter.py   at most 28 calls a minute for each key
writes.py    writes without duplicates, and the jobs that finish them
poller.py    finds new NDRs
webhook.py   wakes the poller
"""

from uuid import UUID

import httpx
from fastapi import APIRouter

from core.types import JobHandler, Ndr, PincodeResult, Shipment, WriteResult
from courier import webhook, wire
from courier.client import Client
from courier.limiter import Limiter
from courier.poller import Poller
from courier.writes import Writes


class TmsCourier:
    def __init__(self, ctx, transport: httpx.BaseTransport | None = None):
        self.ctx = ctx
        self.limiter = Limiter(ctx.db, ctx.clock)
        self.client = Client(ctx, self.limiter, transport)
        self.writes = Writes(ctx, self.client, self.limiter)
        self.poller = Poller(ctx, self.client)

    # ---- reads. They raise CourierDown or NotFound
    def get_ndr(self, tenant_ref: str, awb: str, deadline: float) -> Ndr | None:
        """The NDR of one shipment: the open one if there are several, else the newest. None if there is none."""
        if not wire.SAFE_ID.fullmatch(awb):
            return None
        path, params = wire.ndr(awb)

        def parse(d: dict) -> list[Ndr]:
            return [n for n in map(wire.read_ndr, d["data"]) if n.awb == awb]

        found = self.client.read(tenant_ref, path, params, parse, deadline, priority=1)
        return max(found, key=lambda n: (n.status == "open", n.attempted_at), default=None)

    def get_shipment(self, tenant_ref: str, awb: str, deadline: float, priority: int = 1) -> Shipment:
        return self.client.shipment(tenant_ref, awb, deadline, priority)

    def check_pincode(
        self, tenant_ref: str, pincode: str, deadline: float, conversation_id: UUID | None = None
    ) -> PincodeResult:
        """Give the chat's id to show the check on its timeline."""
        return self.writes.check_pincode(tenant_ref, pincode, deadline, conversation_id)

    # ---- writes. They never raise CourierDown or NotFound
    def commit(
        self, proposal_id: UUID, confirmed_by: str, expected_epoch: int, deadline: float
    ) -> WriteResult:
        return self.writes.commit(proposal_id, confirmed_by, expected_epoch, deadline)

    def send_opt_out(self, conversation_id: UUID, deadline: float) -> WriteResult:
        return self.writes.send_opt_out(conversation_id, deadline)

    def recheck(self, write_id: UUID, by: str, deadline: float) -> WriteResult:
        return self.writes.recheck(write_id, by, deadline)

    # ---- joining the app
    def start(self) -> None:
        """Picks up unsettled writes and starts polling. The web service calls it once the database is open."""
        with self.ctx.db.tx() as conn:
            self.writes.pick_up(conn)
            self.poller.start(conn)

    def router(self) -> APIRouter:
        return webhook.router(self.ctx, self.poller, self.start)

    def job_handlers(self) -> dict[str, JobHandler]:
        return {
            "recover_write": self.writes.recover,
            "opt_out_send": self.writes.opt_out_job,
            "opt_out_retry": self.writes.retry_opt_out,
            "poll_latest": self.poller.poll_latest,
            "poll_sweep": self.poller.poll_sweep,
        }


def build(ctx, transport: httpx.BaseTransport | None = None) -> TmsCourier:
    """`transport` lets a test connect it to the fake TMS without a network."""
    return TmsCourier(ctx, transport)
