import threading
from datetime import timedelta

import pytest

from core import conversations, jobs
from core.clock import Clock
from core.jobs import Runner


def add(ctx, kind="k", tenant="t", **kw):
    with ctx.db.tx() as conn:
        return jobs.schedule(conn, kind, ctx.clock.now(), tenant_ref=tenant, **kw)


def test_many_threads_run_each_job_once(ctx):
    for n in range(30):
        add(ctx, tenant=f"t{n}")
    ran, lock = [], threading.Lock()

    def handler(job):
        with lock:
            ran.append(job["id"])

    runner = Runner(ctx.db, ctx.clock, {"k": handler})
    threads = [threading.Thread(target=runner.run_due) for _ in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert len(ran) == 30 and len(set(ran)) == 30


def test_a_failing_job_is_tried_again_and_a_dead_one_is_picked_up(ctx):
    add(ctx)
    tries = []

    def handler(job):
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError("first time")

    runner = Runner(ctx.db, ctx.clock, {"k": handler})
    assert runner.run_due() == 1 and runner.run_due() == 0
    with ctx.db.tx() as conn:  # as if the process died while it was running
        conn.execute(
            "UPDATE job SET state = 'running', lease_until = %s", (ctx.clock.now() + timedelta(seconds=5),)
        )
    assert runner.run_due() == 0
    ctx.clock.advance(seconds=6)
    assert runner.run_due() == 1 and len(tries) == 2


def test_a_job_can_repeat_itself(ctx):
    add(ctx, "poll_latest")
    runner = Runner(ctx.db, ctx.clock, {"poll_latest": lambda job: ctx.clock.now() + timedelta(minutes=1)})
    assert runner.run_due() == 1 and runner.run_due() == 0
    ctx.clock.advance(minutes=1)
    assert runner.run_due() == 1


def test_lease_allows_one_turn_at_a_time(ctx, make_chat):
    cid = make_chat(ctx)
    with conversations.lease(ctx.db, ctx.clock, cid, "a", wait_s=0) as waited:
        assert waited is False
        with pytest.raises(conversations.Busy), conversations.lease(ctx.db, ctx.clock, cid, "b", wait_s=0.3):
            pass
    with conversations.lease(ctx.db, ctx.clock, cid, "b", wait_s=0) as waited:
        assert waited is False


def test_second_turn_waits_and_is_told(ctx, make_chat):
    cid, real, seen = make_chat(ctx), Clock(), []
    inside, release = threading.Event(), threading.Event()

    def first():
        with conversations.lease(ctx.db, real, cid, "a", wait_s=1):
            inside.set()
            release.wait(3)

    def second():
        with conversations.lease(ctx.db, real, cid, "b", wait_s=3) as waited:
            seen.append(waited)

    a, b = threading.Thread(target=first), threading.Thread(target=second)
    a.start(), inside.wait(3), b.start()
    release.wait(0.3), release.set(), a.join(), b.join()
    assert seen == [True]
