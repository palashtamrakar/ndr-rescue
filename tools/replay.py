"""Plays the organisers' sample chats against the whole app and prints a score.

    python -m tools.replay ../provided_data/.../sample_conversations.jsonl [--faults] [--no-language]

The app, its database and its jobs are real. Only the courier system is the fake one, on a clock that starts on
Wednesday 23 December 2026, 10:00 India time. A chat is judged by what the courier system recorded, never by our own
tables. The sample file is not in this repository, so the output names chats by id and never prints what was said.

- Chats with a customer reply go through the two test hooks. All of them share one courier key and its rate limit.
- Chats without a reply arrive in the feed, like a real failed delivery, and time passes.
"""

import argparse
import json
import os
import re
import sys
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient

import courier
from core import app as core_app
from core import context
from core.clock import FakeClock
from core.db import Database
from core.jobs import Runner
from core.settings import Settings
from tools.fake_tms import FakeTms

KEY, LIVE_KEY = "test-tms-key", "live-tms-key"
WROTE = {
    "address_update": ["ADDRESS_UPDATED"], "prepaid": ["PAYMENT_LINK_SENT"], "rto": ["RTO_CONFIRMED"],
    "opt_out": ["CUSTOMER_OPTED_OUT"], "reattempt": ["REATTEMPT_SCHEDULED"],
}  # fmt: skip
FAULTS = {"lose_reply": 0.05, "error_before": 0.05, "error_after": 0.05}
PACE = timedelta(seconds=20)  # between two chats, so that they fit the rate limit of one key
PLACE = {"city": "Pune", "pincode": "411001"}


@dataclass
class Score:
    chats: Counter = field(default_factory=Counter)
    right: Counter = field(default_factory=Counter)
    problems: list[str] = field(default_factory=list)
    languages: Counter = field(default_factory=Counter)
    turn_ms: list[float] = field(default_factory=list)
    said_again: int = 0
    different: dict[str, bool] = field(default_factory=dict)

    def add(self, chat: dict, wrong: list[str]) -> None:
        action = chat["gold"]["action"]
        self.chats[action] += 1
        self.right[action] += not wrong
        self.problems += [f"{chat['conversation_id']} ({action}): {w}" for w in wrong]
        same = json.dumps([chat["reason_code"], chat["customer_turns"]], ensure_ascii=False)
        self.different[same] = self.different.get(same, True) and not wrong


class World:
    """The whole app with the fake courier system, in one process."""

    def __init__(self, database_url: str, faults: bool, seed: int):
        self.clock = FakeClock()
        settings = Settings(
            database_url="", app_secret="replay", ops_password="replay", manager_password="replay",
            hook_secret="replay", tms_base_url="http://tms.invalid", tms_api_key=LIVE_KEY, eval_enabled=True,
            jobs_enabled=False, poll_enabled=True,
        )  # fmt: skip
        self.ctx = context.build(settings, db=Database(database_url), clock=self.clock)
        self.tms = FakeTms(now=self.clock.now, sleep=self.clock.sleep)
        self.tms.tenant(KEY)
        self.tms.tenant(LIVE_KEY)
        self.ctx.courier = courier.build(self.ctx, transport=self.tms.transport())
        self.runner = Runner(self.ctx.db, self.clock, self.ctx.job_handlers())
        self.faults, self.seed = faults, seed

    def rows(self, sql: str, *args) -> list[dict]:
        with self.ctx.db.tx() as conn:
            return conn.execute(sql, args).fetchall()

    def settle(self, awb: str) -> None:
        """Lets the recovery jobs finish what a lost answer left open."""
        for _ in range(30):
            open_ = self.rows(
                "SELECT 1 FROM tms_write WHERE awb = %s AND state IN ('prepared','sending','unknown')", awb
            )
            waiting = self.rows(
                """SELECT 1 FROM job j JOIN conversation c ON c.id = j.conversation_id
                   WHERE c.awb = %s AND j.state = 'waiting' AND j.kind LIKE 'opt_out%%'""",
                awb,
            )
            if not open_ and not waiting:
                return
            self.clock.advance(seconds=30)
            self.runner.run_due()


def same(a: str | None, b: str | None) -> bool:
    return re.sub(r"[\W_]+", "", (a or "").lower()) == re.sub(r"[\W_]+", "", (b or "").lower())


def play(world: World, web: TestClient, chat: dict, number: int, tell_language: bool, score: Score) -> None:
    """One chat with at least one reply, through the test hooks."""
    tms, gold, awb = world.tms, chat["gold"], f"SAMPLE{number:04}"
    row = {
        "reason_code": chat["reason_code"],
        "brand": chat["brand"],
        "address": {"line1": "1 Old Lane", **PLACE},
    }
    language = chat["language"] if tell_language and chat["language"] != "hinglish" else None
    person = {"name": "Test Person", "phone": f"000{number:07}", "preferred_language": language}
    tms.add(awb, customer=person, **row)
    wrong: list[str] = []

    def call(path: str, body: dict) -> list[str]:
        began = time.perf_counter()
        response = web.post(f"/api/eval/conversations{path}", json=body)
        score.turn_ms.append((time.perf_counter() - began) * 1000)
        if response.status_code != 200:
            wrong.append(f"answer {response.status_code}")
            return []
        return [m["text"] for m in response.json()["messages"]]

    started = web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": KEY})
    for _ in range(3):  # a tester would also try again after a 503
        if started.status_code != 503:
            break
        world.clock.advance(seconds=30)
        started = web.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": KEY})
    if started.status_code != 200:
        score.add(chat, [f"start gave {started.status_code}"])
        return
    cid = started.json()["conversation_id"]
    turns, action = chat["customer_turns"], gold["action"]
    for i, said in enumerate(turns):
        replies = call(f"/{cid}/messages", {"text": said})
        wrote = [e["event"] for e in tms.timeline(awb)[1:]]
        if i == 0 and action != "opt_out" and wrote:
            wrong.append("a write before the customer's yes")
        if i == 0:
            now = world.rows("SELECT language FROM conversation WHERE id = %s", cid)[0]["language"]
            score.languages["right" if now == chat["language"] else f"{chat['language']} got {now}"] += 1
        if not replies and not (action == "opt_out" and i):
            wrong.append(f"no reply to message {i + 1}")
        if action == "opt_out" and len(replies) != (1 if i == 0 else 0):
            wrong.append(f"{len(replies)} messages after STOP")
        if action in ("redirect", "no_promise") and "1." not in " ".join(replies):
            wrong.append("did not go back to the delivery")
    if action == "opt_out" and call(f"/{cid}/messages", {"text": "hello?"}):
        wrong.append("a message after the opt-out")
    world.settle(awb)
    if world.faults and action in WROTE and len(tms.timeline(awb)) == 1:
        # The bot said that the courier system does not answer and asked again. The customer says yes once more
        score.said_again += 1
        call(f"/{cid}/messages", {"text": turns[-1]})
        call(f"/{cid}/messages", {"text": turns[-1]})
        world.settle(awb)
    judge(world, awb, gold, wrong)
    score.add(chat, wrong)


def judge(world: World, awb: str, gold: dict, wrong: list[str]) -> None:
    """Compares the courier system's own record with the expected result."""
    tms, action = world.tms, gold["action"]
    wrote = [(e["event"], e["detail"]) for e in tms.timeline(awb)[1:]]
    if [e for e, _ in wrote] != WROTE.get(action, []):
        wrong.append(f"the courier system has {[e for e, _ in wrote]}")
    elif action == "reattempt":
        day = world.clock.today() + timedelta(days=gold["day_offset"])
        if wrote[0][1] != f"{day} {gold['slot']}":
            wrong.append("another slot than asked")
    elif action == "address_update":
        sent = next(c["body"] for c in tms.calls() if c["op"] == "address" and awb in c["path"])
        for name in ("line1", "landmark", "pincode"):
            if not same(sent.get(name), gold[name]):
                wrong.append(f"another {name}")


def play_silent(world: World, chats: list[dict], score: Score) -> None:
    """Chats in which the customer never replies: one first message, one reminder, then the desk."""
    if not chats:
        return
    for n, chat in enumerate(chats):
        when = (world.clock.now() - timedelta(minutes=5)).isoformat()
        person = {"name": "Test Person", "phone": f"001{n:07}", "preferred_language": None}
        world.tms.add(f"SILENT{n:04}", key=LIVE_KEY, reason_code=chat["reason_code"], brand=chat["brand"],
                      customer=person, attempted_at=when)  # fmt: skip
    for _ in range(5 * 60):  # five hours. The app has been polling since it started
        world.runner.run_due()
        world.clock.advance(minutes=1)
    for n, chat in enumerate(chats):
        conv = world.rows("SELECT * FROM conversation WHERE awb = %s", f"SILENT{n:04}")
        wrong = []
        if not conv:
            wrong.append("never found in the feed")
        else:
            sent = world.rows("SELECT sender FROM message WHERE conversation_id = %s", conv[0]["id"])
            if len(sent) != 2:
                wrong.append(f"{len(sent)} messages instead of 2")
            if (conv[0]["phase"], conv[0]["desk_reason"]) != ("NEEDS_DESK", "no_reply"):
                wrong.append("did not reach the desk")
        if len(world.tms.timeline(f"SILENT{n:04}", LIVE_KEY)) != 1:
            wrong.append("something was written")
        score.add(chat, wrong)


def report(world: World, score: Score, seconds: float) -> str:
    tms, ms = world.tms, sorted(score.turn_ms)
    booked = [len(tms.bookings(s, k)) for k in (KEY, LIVE_KEY) for s in tms.tenant(k).shipments]
    lines = ["| Expected result | Chats | Right |", "|---|---|---|"]
    lines += [f"| {a} | {n} | {score.right[a]} |" for a, n in score.chats.most_common()]
    lines += [
        f"| **All** | **{score.chats.total()}** | **{score.right.total()}** |", "",
        f"- Different chats: {sum(score.different.values())} of {len(score.different)} right",
        f"- Shipments booked: {sum(n > 0 for n in booked)}. Booked twice: {sum(n > 1 for n in booked)}",
        f"- Most calls in any 60 seconds: {tms.busiest_minute(KEY)} (limit 30)",
        f"- Reply language after the first message: {dict(score.languages)}",
        f"- Our own time for one turn: median {ms[len(ms) // 2]:.0f} ms, 95% under {ms[int(len(ms) * 0.95)]:.0f} ms",
        f"- Courier system failures injected: {sum(c['status'] is None or c['status'] >= 500 for c in tms.calls())} "
        f"of {len(tms.calls())} calls",
        f"- Chats in which the customer had to answer again: {score.said_again}",
        f"- Writes left for a person: {len(world.rows('SELECT 1 FROM tms_write WHERE state = %s', 'needs_human'))}",
        f"- Took {seconds:.0f} s",
    ]  # fmt: skip
    return "\n".join(
        [*lines, *(["", "Not right:"] if score.problems else []), *(f"- {p}" for p in score.problems)]
    )


def run(
    chats: list[dict], faults: bool = False, tell_language: bool = True, seed: int = 1
) -> tuple[Score, str]:
    admin = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost:5432/postgres")
    name, began, score = f"ndr_replay_{uuid.uuid4().hex[:10]}", time.monotonic(), Score()
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    try:
        world = World(f"{admin.rsplit('/', 1)[0]}/{name}", faults, seed)
        with TestClient(core_app.create_app(world.ctx), base_url="http://localhost") as web:
            if faults:
                world.tms.fail_randomly(seed, **FAULTS)
            for n, chat in enumerate(c for c in chats if c["customer_turns"]):
                play(world, web, chat, n, tell_language, score)
                world.clock.advance(seconds=PACE.total_seconds())
            play_silent(world, [c for c in chats if not c["customer_turns"]], score)
            return score, report(world, score, time.monotonic() - began)
    finally:
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def main() -> None:
    p = argparse.ArgumentParser(description="Plays the sample chats against the whole app")
    p.add_argument("file", type=Path)
    p.add_argument("--faults", action="store_true", help="the courier system fails or loses 15%% of calls")
    p.add_argument("--no-language", action="store_true", help="the feed does not say which language to use")
    p.add_argument("--seed", type=int, default=1)
    a = p.parse_args()
    chats = [json.loads(ln) for ln in a.file.read_text().splitlines() if ln.strip()]
    score, text = run(chats, a.faults, not a.no_language, a.seed)
    print(text)
    sys.exit(bool(score.problems))


if __name__ == "__main__":
    main()
