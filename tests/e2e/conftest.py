"""The whole app with its four real parts. Only the courier system is fake, on a clock that starts on
Wednesday 23 December 2026, 10:00 India time."""

from itertools import count

import pytest
from fastapi.testclient import TestClient

import courier
from core import app as core_app
from core.db import Database
from core.jobs import Runner
from core.settings import PARTS
from tools.fake_tms import FakeTms

KEY = "test-tms-key"


@pytest.fixture
def real_ctx(make_ctx):
    return make_ctx(real=PARTS)


@pytest.fixture
def world(real_ctx, clock, monkeypatch):
    monkeypatch.setattr(Database, "open", lambda self: None)  # the test run opened it, and still needs it
    monkeypatch.setattr(Database, "close", lambda self: None)
    tms = FakeTms(now=clock.now, sleep=clock.sleep)
    real_ctx.courier = courier.build(real_ctx, transport=tms.transport())
    with TestClient(core_app.create_app(real_ctx), base_url="http://localhost") as web:
        yield tms, web


class Customer:
    """Plays one customer and remembers the bot's last answer in `heard`."""

    def __init__(self, ctx, tms, web, awb, reason="CUSTOMER_NOT_REACHABLE", lang="en", cod=True, known=True,
                 amount=649):  # fmt: skip
        self.ctx, self.tms, self.web, self.awb = ctx, tms, web, awb
        tms.add(
            awb, brand="boAt", reason_code=reason, payment_mode="COD" if cod else "PREPAID",
            cod_amount=amount if cod else 0,
            customer={"name": "Test Person", "phone": "0000000001", "preferred_language": lang},
        )  # fmt: skip
        r = web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": KEY})
        assert r.status_code == 200, r.text
        self.cid = r.json()["conversation_id"]
        self.heard = "\n".join(m["text"] for m in r.json()["messages"])
        if not known:  # the courier system has never heard of this parcel
            tms.tenant(KEY).shipments.pop(awb)

    def say(self, *texts: str) -> str:
        """The answer to the last of them. Empty if the bot said nothing."""
        for text in texts:
            r = self.web.post(f"/api/eval/conversations/{self.cid}/messages", json={"text": text})
            assert r.status_code == 200, r.text
            self.heard = "\n".join(m["text"] for m in r.json()["messages"])
        return self.heard

    def tap(self, number: int) -> str:
        """Presses a button under the bot's last message. It sends exactly what the page would send."""
        with self.ctx.db.tx() as conn:
            sql = (
                "SELECT options FROM message WHERE conversation_id = %s AND sender = 'bot' ORDER BY seq DESC"
            )
            row = conn.execute(sql + " LIMIT 1", (self.cid,)).fetchone()
        return self.say(row["options"][number - 1]["send"])

    def wait(self, minutes: int) -> None:
        """Time passes and the due jobs run."""
        runner = Runner(self.ctx.db, self.ctx.clock, self.ctx.job_handlers())
        for _ in range(minutes):
            self.ctx.clock.advance(minutes=1)
            runner.run_due()

    @property
    def row(self) -> dict:
        with self.ctx.db.tx() as conn:
            return conn.execute("SELECT * FROM conversation WHERE id = %s", (self.cid,)).fetchone()

    def wrote(self) -> list[tuple[str, str]]:
        """What the courier system recorded for this parcel: (event, detail)."""
        return [(e["event"], e["detail"]) for e in self.tms.timeline(self.awb)[1:]]


@pytest.fixture
def customer(real_ctx, world):
    """customer(reason="ADDRESS_ISSUE", lang="hi", cod=False, known=False). The first message is already sent."""
    number = count(1)
    return lambda **kw: Customer(real_ctx, *world, f"CHAT{next(number):04}", **kw)
