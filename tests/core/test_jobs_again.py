"""A job that wants to run again while a new one of the same kind is waiting already."""

from datetime import timedelta

import pytest

from core import jobs
from core.jobs import Runner


@pytest.fixture
def clash(ctx, make_chat):
    """clash(ends, new_in=60) runs a job. While it runs, a new one is planned `new_in` seconds from now, then the job
    `ends(now)`. Returns the runner, the times it ran and a way to look at the rows."""

    def run(ends, new_in=60):
        cid, now, ran = make_chat(ctx), ctx.clock.now(), []

        def handler(job):
            ran.append(ctx.clock.now() - now)
            if len(ran) == 1:
                with ctx.db.tx() as conn:
                    jobs.schedule(conn, "call_watch", now + timedelta(seconds=new_in), cid)
                return ends(now)

        with ctx.db.tx() as conn:
            jobs.schedule(conn, "call_watch", now, cid)

        def rows():
            with ctx.db.tx() as conn:
                return conn.execute("SELECT * FROM job WHERE kind = 'call_watch' ORDER BY run_at").fetchall()

        return Runner(ctx.db, ctx.clock, {"call_watch": handler}), ran, rows

    return run


@pytest.mark.parametrize(("again_in", "new_in"), [(5, 60), (60, 5)])
def test_the_new_one_does_the_work_at_the_earlier_time(ctx, clash, again_in, new_in):
    runner, ran, rows = clash(lambda now: now + timedelta(seconds=again_in), new_in)
    assert runner.run_one()
    assert sorted(r["state"] for r in rows()) == ["done", "waiting"]
    ctx.clock.advance(seconds=5)
    runner.run_due()
    ctx.clock.advance(minutes=5)
    runner.run_due()
    assert ran == [timedelta(0), timedelta(seconds=5)]
    assert [r["state"] for r in rows()] == ["done", "done"]


def test_also_after_an_error(clash, ctx):
    runner, ran, rows = clash(lambda now: 1 / 0)
    assert runner.run_one()
    assert sorted(r["state"] for r in rows()) == ["done", "waiting"]
    ctx.clock.advance(minutes=1)
    runner.run_due()
    assert len(ran) == 2 and not runner.run_one()
