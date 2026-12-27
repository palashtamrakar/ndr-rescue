"""Each test run gets its own Postgres database and drops it afterwards, so sessions can run side by side."""

import os
import uuid
from datetime import timedelta

import psycopg
import pytest

from console import checked
from core import context, conversations
from core.clock import FakeClock
from core.db import Database
from core.secrets import ensure_tenant
from core.settings import PARTS, Settings
from core.types import Ndr

ADMIN = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost:5432/postgres")


@pytest.fixture(scope="session")
def database():
    name = f"ndr_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    db = Database(ADMIN.rsplit("/", 1)[0] + "/" + name)
    try:
        db.open()
        db.apply_schema()
        yield db
    finally:
        db.close()
        with psycopg.connect(ADMIN, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def db(database):
    with database.tx() as conn:
        tables = conn.execute(
            "SELECT string_agg(quote_ident(tablename), ',') AS t FROM pg_tables WHERE schemaname = 'public'"
        )
        conn.execute("SET LOCAL app.empty_all = 'on'")  # the override report is guarded against this
        conn.execute(f"TRUNCATE {tables.fetchone()['t']} RESTART IDENTITY CASCADE")
    return database


@pytest.fixture(autouse=True)
def no_real_export(monkeypatch, tmp_path):
    """The clean-up job would empty the real file with checked messages: the clock in the tests runs years ahead."""
    monkeypatch.setattr(checked, "FOLDER", tmp_path / "private")


@pytest.fixture
def overrides_on(db):
    """A manager has allowed operators to override a STOP. It is off otherwise."""
    with db.tx() as conn:
        conversations.allow_override(conn, True, "human:Ritu", FakeClock().now())


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def good_env() -> dict[str, str]:
    """The smallest set of settings with which the app starts."""
    return {
        "DATABASE_URL": "postgresql://localhost/x", "APP_SECRET": "a long random text for the tests",
        "OPS_PASSWORD": "a good desk password", "MANAGER_PASSWORD": "a good manager password",
        "HOOK_SECRET": "a good hook secret", "TMS_BASE_URL": "https://tms.example", "TMS_API_KEY": "tms-key-of-a-test",
    }  # fmt: skip


def make_settings(**kw) -> Settings:
    base = dict(
        database_url="unused", app_secret="test-secret", ops_password="test-password",
        manager_password="test-manager", hook_secret="test-hook",
        tms_base_url="http://tms.invalid", tms_api_key="test-tms-key", eval_enabled=True, jobs_enabled=False,
        fakes=frozenset(PARTS),
    )  # fmt: skip
    return Settings(**{**base, **kw})


@pytest.fixture
def make_ctx(db, clock):
    """make_ctx(real=("chat",)) builds the app with the chat part real and the rest fake."""

    def make(real: tuple[str, ...] = (), **kw) -> context.Context:
        return context.build(make_settings(fakes=frozenset(PARTS) - set(real), **kw), db=db, clock=clock)

    return make


@pytest.fixture
def ctx(make_ctx):
    return make_ctx()


@pytest.fixture
def make_chat(clock):
    """make_chat(ctx, reason_code="ADDRESS_ISSUE") saves an invented NDR and its chat, and returns the chat id."""
    count = iter(range(1, 10_000))

    def make(ctx: context.Context, mode: str = "live", **kw):
        n = next(count)
        base = dict(
            ndr_id=f"NDRTEST{n:05}", awb=f"AWBTEST{n:05}", reason_code="CUSTOMER_NOT_REACHABLE",
            attempted_at=clock.now() - timedelta(minutes=5), brand="boAt", cod_amount=649, item_name="Trimmer",
            customer_name="Test Person", phone=f"00000{n:05}", preferred_language="en",
            address={"line1": "1 Old Lane", "city": "Pune", "pincode": "411001"},
        )  # fmt: skip
        ndr = Ndr(**{**base, **kw})
        with ctx.db.tx() as conn:
            ref = ensure_tenant(
                conn, ctx.box, ctx.settings.tms_api_key if mode == "live" else "tester-key", mode
            )
            cid, _ = conversations.create_for_ndr(
                conn, ctx.box, ndr, ref, mode, "eval" if mode == "eval" else "poll", clock.now(),
                ctx.settings.opt_out_scope,
            )  # fmt: skip
        if hasattr(ctx.courier, "add"):
            ctx.courier.add(ndr)
        return cid

    return make
