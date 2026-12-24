"""The real courier part joined to the fake TMS, with the test clock and no network."""

import time

import pytest

import courier
from core import conversations, proposals
from core.jobs import Runner
from tools.fake_tms import FakeTms

PAYLOADS = {
    "reattempt": {"date": "2026-12-24", "slot": "evening"},
    "address": {"line1": "14 New Street", "landmark": "water tank", "pincode": "411045"},
    "payment_mode": {"mode": "prepaid"},
    "rto": {"reason": "customer_refused"},
}


def soon(seconds: float = 25) -> float:
    return time.monotonic() + seconds


class World:
    """One app with its own fake TMS, and short names for what the tests do again and again."""

    def __init__(self, ctx, tms, make_chat):
        self.ctx, self.tms, self._make_chat, self.n = ctx, tms, make_chat, 0
        self.courier = ctx.courier

    def chat(self, awb: str | None = None, **kw):
        """A chat and its shipment on the fake TMS. Returns (chat id, awb)."""
        self.n += 1
        awb = awb or f"DLVT{self.n:04}"
        if awb not in self.tms.tenant().shipments:
            self.tms.add(awb)
        cid = self._make_chat(self.ctx, awb=awb, **kw)
        with self.ctx.db.tx() as conn:
            conversations.update(conn, cid, phase="AWAITING_CONFIRMATION")
            conn.execute("UPDATE job SET state = 'cancelled' WHERE conversation_id = %s", (cid,))
        return cid, awb

    def propose(self, cid, op="reattempt", source="customer", **payload):
        with self.ctx.db.tx() as conn:
            return proposals.create(conn, cid, op, {**PAYLOADS[op], **payload}, source, self.ctx.clock.now())[
                "id"
            ]

    def commit(self, proposal_id, epoch=0, seconds=25, by="message:2"):
        return self.courier.commit(proposal_id, by, epoch, soon(seconds))

    def book(self, cid, op="reattempt", **payload):
        return self.commit(self.propose(cid, op, **payload))

    def stop(self, cid):
        with self.ctx.db.tx() as conn:
            conversations.suppress(conn, cid, "customer", self.ctx.clock.now())

    def take_over(self, cid, epoch=0):
        with self.ctx.db.tx() as conn:
            assert conversations.change_owner(conn, cid, "human:Fatima", epoch, self.ctx.clock.now())

    def run_jobs(self, **later) -> int:
        self.ctx.clock.advance(**later)
        return Runner(self.ctx.db, self.ctx.clock, self.ctx.job_handlers()).run_due()

    def row(self, table, **where):
        rows = self.rows(table, **where)
        assert len(rows) == 1, f"{len(rows)} rows in {table}"
        return rows[0]

    def rows(self, table, **where):
        test = " AND ".join(f"{k} = %({k})s" for k in where) or "true"
        with self.ctx.db.tx() as conn:
            return conn.execute(f"SELECT * FROM {table} WHERE {test}", where).fetchall()

    def keys(self, op="reattempt") -> list[str]:
        """The key of each write call that reached the TMS."""
        return [c["idem"] for c in self.tms.calls(op)]


@pytest.fixture
def world(make_ctx, make_chat, clock):
    ctx = make_ctx(real=("courier",), poll_enabled=True)
    tms = FakeTms(now=clock.now, sleep=clock.sleep)
    tms.tenant(ctx.settings.tms_api_key)
    ctx.courier = courier.build(ctx, transport=tms.transport())
    # A courier write counts as sent once the fake TMS has it. No transaction may be open at that moment
    tms.on_call = lambda: _no_open_transaction(ctx.db)
    tms.open_transactions = []

    def _no_open_transaction(db):
        with db.pool.connection() as conn:
            n = conn.execute(
                """SELECT count(*) AS n FROM pg_stat_activity WHERE datname = current_database()
                   AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%%'"""
            ).fetchone()["n"]
        tms.open_transactions.append(n)

    return World(ctx, tms, make_chat)
