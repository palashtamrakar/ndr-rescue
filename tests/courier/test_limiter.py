"""Never over 30 calls in any 60 seconds, whoever asks and from however many copies of the app."""

import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from core.secrets import ensure_tenant
from courier.limiter import Limited, Limiter

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def ref(ctx):
    with ctx.db.tx() as conn:
        return ensure_tenant(conn, ctx.box, "test-tms-key", "live")


def busiest(times, seconds):
    times = sorted(times)
    return max(sum(t <= u < t + seconds for u in times) for t in times)


def test_priorities_and_waiting(ctx, clock, ref):
    limiter = Limiter(ctx.db, clock)
    for priority, allowed in ((3, 16), (2, 22), (1, 28), (0, 28)):
        while limiter.try_take(ref, priority) == 0:
            pass
        with ctx.db.tx() as conn:
            assert conn.execute("SELECT count(*) AS n FROM api_call").fetchone()["n"] == allowed
    assert limiter.try_take(ref, 0) == 61  # all were made at one moment
    with pytest.raises(Limited) as e:
        limiter.take(ref, 0, time.monotonic() + 20)
    assert e.value.wait == 61
    with ctx.db.tx() as conn:
        other = ensure_tenant(conn, ctx.box, "another-key", "eval")
    assert limiter.try_take(other, 3) == 0  # each key has its own limit
    began = clock.now()
    limiter.take(ref, 0, time.monotonic() + 100)
    assert clock.now() - began == timedelta(seconds=61)


def test_any_60_seconds_over_ten_busy_minutes(ctx, clock, ref):
    limiter, times = Limiter(ctx.db, clock), []
    while len(times) < 280:
        clock.advance(seconds=0.4)
        if limiter.try_take(ref, len(times) % 2) == 0:
            times.append(clock.now().timestamp())
    assert busiest(times, 60) == 28


def test_a_429_holds_every_call(ctx, clock, ref):
    limiter = Limiter(ctx.db, clock)
    limiter.hold(ref, 30)
    limiter.hold(ref, 5)  # a shorter one does not end it
    assert limiter.try_take(ref, 0) == 30
    clock.advance(seconds=30)
    assert limiter.try_take(ref, 0) == 0


def test_threads_share_one_count(ctx, clock, ref):
    limiter, got = Limiter(ctx.db, clock), []

    def go():
        for _ in range(8):
            got.append(limiter.try_take(ref, 1))

    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sum(w == 0 for w in got) == 28


WORKER = """
import sys, time
from core.clock import Clock
from core.db import Database
from courier.limiter import Limiter
db = Database(sys.argv[1], size=4)
db.open()
limiter, ends = Limiter(db, Clock(), window_s=2), time.monotonic() + 5
print("ready", flush=True)
sys.stdin.readline()
while time.monotonic() < ends:
    if limiter.try_take(sys.argv[2], 1) == 0:
        print(time.time(), flush=True)
    else:
        time.sleep(0.005)
db.close()
"""


def test_two_processes_share_one_count(ctx, ref):
    """With the real clock and a window of 2 seconds instead of 61."""
    run = lambda: subprocess.Popen(
        [sys.executable, "-c", WORKER, ctx.db.pool.conninfo, ref], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, text=True, cwd=ROOT, env={"PYTHONPATH": str(ROOT / "src")},
    )  # fmt: skip
    both = [run(), run()]
    assert [p.stdout.readline() for p in both] == ["ready\n"] * 2
    for p in both:
        p.stdin.write("go\n")
        p.stdin.flush()
    times = [[float(x) for x in p.communicate(timeout=20)[0].split()] for p in both]
    assert all(times), "both processes must have made calls"
    assert 56 <= len(times[0] + times[1]) <= 28 * 3
    assert busiest(times[0] + times[1], 1.95) <= 28


def test_commits_wait_for_a_free_call_or_leave_it_to_the_job(world):
    for _ in range(12):  # 2 calls each: the first 24 fit, then the limit holds
        assert world.book(world.chat()[0]).state == "succeeded"
    late, awb = world.chat()
    world.tms.fail("slow", on="any", seconds=0, times=0)
    for _ in range(3):
        world.courier.get_shipment(
            world.row("conversation", id=late)["tenant_ref"], awb, time.monotonic() + 5
        )
    got = world.book(late)
    assert got.state == "unknown" and world.tms.bookings(awb) == []
    for _ in range(5):
        world.run_jobs(seconds=20)
    assert len(world.tms.bookings(awb)) == 1
    assert world.tms.busiest_minute() <= 28
    assert not [c for c in world.tms.calls() if c["status"] == 429]
