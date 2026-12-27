"""The console is real here, the other three parts are fake."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from core import conversations, messages, proposals
from core.app import create_app
from core.jobs import Runner


class Desk:
    """One logged-in person, with the calls the pages make."""

    def __init__(self, app, name: str, password: str, base_url: str = "http://localhost"):
        self.name = name
        self.web = TestClient(app, base_url=base_url, follow_redirects=False)
        if name:
            response = self.web.post("/ops/login", data={"email": f"{name}@dellivery.com", "password": password})
            assert response.status_code == 303, response.text

    def get(self, path: str, **params):
        return self.web.get(f"/ops/api{path}", params=params)

    def post(self, path: str, body: dict | None = None):
        return self.web.post(f"/ops/api{path}", json=body or {})

    def view(self, cid) -> dict:
        response = self.get(f"/conversations/{cid}")
        assert response.status_code == 200, response.text
        return response.json()

    def epoch(self, cid) -> int:
        return self.view(cid)["chat"]["epoch"]

    def chat(self, cid, action: str, body: dict | None = None):
        """An action on one chat, with the epoch as this person sees it now."""
        happened = {"happened": "helped"} if action in ("close", "handback") else {}
        return self.post(f"/conversations/{cid}/{action}", {"epoch": self.epoch(cid), **happened, **(body or {})})

    def take(self, cid):
        response = self.chat(cid, "takeover")
        assert response.status_code == 200, response.text

    def say(self, cid, text: str):
        return self.chat(cid, "messages", {"text": text})


@pytest.fixture
def ctx(make_ctx):
    return make_ctx(real=("console",))


@pytest.fixture
def app(ctx, database, monkeypatch):
    monkeypatch.setattr(database, "close", lambda: None)  # the test run still needs it
    built = create_app(ctx)
    with TestClient(built):  # runs the start and stop steps
        yield built


@pytest.fixture
def desk(app):
    return Desk(app, "Fatima", "test-password")


@pytest.fixture
def other(app):
    return Desk(app, "Ravi", "test-password")


@pytest.fixture
def boss(app):
    return Desk(app, "Ritu", "test-manager")


class World:
    """Short ways to move a chat into a state, through the same core functions the app uses."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.runner = Runner(ctx.db, ctx.clock, ctx.job_handlers())

    def sql(self, query: str, *args) -> list[dict]:
        with self.ctx.db.tx() as conn:
            cursor = conn.execute(query, args)
            return cursor.fetchall() if cursor.description else []

    def conv(self, cid) -> dict:
        with self.ctx.db.tx() as conn:
            return conversations.get(conn, cid)

    def stop(self, cid):
        """The customer says STOP while a person runs the chat."""
        self.ctx.chat.handle_customer_message(cid, "stop")
        assert self.conv(cid)["stop_requested_at"]

    def customer(self, cid, text: str) -> dict:
        with self.ctx.db.tx() as conn:
            return messages.save_customer(conn, cid, text, self.ctx.clock.now())[0]

    def write(
        self, cid, op: str = "reattempt", payload: dict | None = None, result=None, by: str | None = None
    ):
        """A proposal, the customer's yes and the commit."""
        now = self.ctx.clock.now()
        payload = (
            payload
            or {
                "reattempt": {"date": "2026-12-24", "slot": "evening"},
                "address": {"line1": "9 New Road", "landmark": "temple", "pincode": "411002"},
                "payment_mode": {"mode": "prepaid"},
                "rto": {"reason": "customer_refused"},
            }[op]
        )
        with self.ctx.db.tx() as conn:
            proposal = proposals.create(conn, cid, op, payload, "customer", now)
        if by is None:
            by = f"message:{self.customer(cid, 'yes')['seq']}"
        if result:
            self.ctx.courier.next_results = [result]
        return self.ctx.courier.commit(proposal["id"], by, self.conv(cid)["owner_epoch"], 0)

    def reading(self, cid, **fields) -> str:
        """A customer message and what the reader is said to have made of it. Returns the message id."""
        message = self.customer(cid, fields.pop("text", "hello"))
        row = {
            "message_id": message["id"],
            "conversation_id": cid,
            "created_at": self.ctx.clock.now(),
            "model_version": "fake",
            "status": "ok",
            "acts": ["request_slot"],
            "why": "fake",
            **fields,
        }
        columns, marks = ", ".join(row), ", ".join(["%s"] * len(row))
        self.sql(f"INSERT INTO message_reading ({columns}) VALUES ({marks})", *row.values())
        return str(message["id"])


@pytest.fixture
def world(ctx):
    return World(ctx)


def nowhere() -> str:
    return str(uuid4())
