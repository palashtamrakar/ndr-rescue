"""One customer message, step by step: docs/system-design.md, section 8. The step numbers below are its steps."""

import re
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from psycopg import Connection
from starlette.concurrency import run_in_threadpool

from chat import (
    chat_routes,
    engine,
    eval_routes,
    house,
    limits,
    questions,
    readings,
    reminders,
    reviewer,
    serious,
    spoken,
    stop,
    templates,
    words,
)
from chat.engine import CheckPincode, Commit, Decision, Heard, PincodeChecked, View, Written
from core import calls, conversations, events, handoffs, jobs, messages, private, proposals
from core.clock import IST
from core.types import BotMessage, CourierDown, NotFound, Question, Reading, TurnResult, WriteResult

BY_COURIER = ("WRITING", "BOOKED", "RETURNING")  # only the courier part moves a chat into these
TAMIL_CITIES = ("chennai", "coimbatore")
JOB_TURN_S = 20  # for one turn inside a job, so the job threads stay free
TELL_AGAIN = timedelta(seconds=15)


@dataclass
class Running:
    """A turn that is being handled now, so the same text sent twice at once gets one answer."""

    done: threading.Event = field(default_factory=threading.Event)
    result: TurnResult | None = None


class ChatService:
    def __init__(self, ctx):
        self.ctx = ctx
        self._running: dict[tuple[UUID, str], Running] = {}
        self._guard = threading.Lock()

    # ---- What other parts call
    def start(self, conversation_id: UUID) -> TurnResult:
        """Sends the opener once. A parcel that is already settled gets no opener: a test hook is told what is
        recorded, a live customer is not messaged at all."""
        with self.ctx.db.tx() as conn:
            stopped = (conversations.get(conn, conversation_id)["shipment"] or {}).get("opted_out")
            conv = conversations.lock(conn, conversation_id, person=bool(stopped))
            if conv["phase"] != "NEW" or conv["suppressed"] or conv["owner"] != "bot":
                return TurnResult([], conv["phase"])
            if (conv["shipment"] or {}).get("opted_out"):
                stop.silence(self.ctx, conn, conversation_id, "tms")
                return TurnResult([], "OPTED_OUT")
            settled = reminders.settled_phase(conv["shipment"])
            if settled or conv["draft"].get("closed"):
                draft = conv["draft"] | reminders.over(settled)
                conversations.update(conn, conversation_id, phase=settled or "CLOSED_POLITELY", draft=draft)
                if conv["mode"] == "live":
                    return TurnResult([], settled or "CLOSED_POLITELY")
            conv = conversations.get(conn, conversation_id)
            view = self.view(conn, conv)
        d = engine.decide(view, engine.Started())
        return self.apply(conversation_id, conv["owner_epoch"], d, only_in=view.phase)

    def handle_customer_message(
        self,
        conversation_id: UUID,
        text: str,
        client_id: str | None = None,
        deadline: float | None = None,
        seen: int | None = None,
    ) -> TurnResult:
        """`seen` is the newest message of ours that the customer had on the screen, if their page says so."""
        deadline = deadline or time.monotonic() + self.ctx.settings.turn_deadline_s
        row, new, conv = self._save(conversation_id, text, client_id, seen)  # 1
        if not new:
            return self._again(conv, row, deadline)
        return self._handle(conv, row, deadline)

    def _handle(
        self, conv: dict, row: dict, deadline: float, patient: bool = False, again: bool = False
    ) -> TurnResult:
        """Safe to repeat for the same message: it is answered once. If the chat stays busy, a `patient` caller
        gets Busy, and the customer hears nothing. `again`: the page sent it once more, because its first turn died.
        That turn may still hold the chat, so a busy chat must not count as the answer: `finish_message` gives it."""
        if conv["suppressed"]:
            return TurnResult([], conv["phase"])
        reading = self._read(conv, row)  # 2
        result = stop.gate(self, conv["id"], reading, row["id"])  # 3 to 6
        if result is None:
            try:
                result = self._turn(conv, row, reading, deadline, patient or again)
            except conversations.Busy:
                if patient:
                    raise
                return self._busy(conv["id"], heard=(row, reading))
        else:
            self._note_report(conv["id"], row)
        with (
            self.ctx.db.tx() as conn
        ):  # done already, unless another message with the same text got the answer
            readings.finish(conn, row["id"], result.action_taken)
        return result

    def _note_report(self, cid: UUID, row: dict) -> None:
        """The bot stays silent, because of a possible STOP or because a person has the chat. A serious report must
        still be seen, so it is added to the case."""
        kind = serious.kind(row["body"])
        if kind is None:
            return
        with self.ctx.db.tx() as conn:
            if not conversations.lock(conn, cid)["suppressed"]:
                handoffs.open(conn, cid, "serious", self.ctx.clock.now(), about=kind)

    def choose_language(self, conversation_id: UUID, language: str) -> None:
        """The button on the page. It is no message of the customer, so nothing is read. The page's own words change at
        once, and the open question comes once more. After a STOP, or a maybe, the chat stays silent."""
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, conversation_id)
            if language not in self.ctx.brands.get(conversations.ndr_of(conn, conversation_id)["brand"]).languages:
                raise HTTPException(422, "not a language of this chat")
            if language == conv["language"] and conv["draft"].get("language"):
                return
            lately = conn.execute(
                "SELECT count(*) AS n FROM event WHERE conversation_id = %s AND kind = 'language_chosen' AND at > %s",
                (conversation_id, now - timedelta(minutes=1)),
            ).fetchone()
            if lately["n"] >= limits.LANGUAGES_PER_MINUTE:
                raise limits.too_many()
            conversations.update(conn, conversation_id, language=language, draft=conv["draft"] | {"language": language})
            events.record(conn, "language_chosen", now, conversation_id, actor="customer", language=language)
        try:
            with self.lease(conversation_id, 5):
                with self.ctx.db.tx() as conn:
                    conv = conversations.get(conn, conversation_id)
                    view = self.view(conn, conv)
                if conv["owner"] != "bot" or conv["suppressed"] or conv["stop_check"] or conv["language"] != language:
                    return
                d = engine.in_another_language(view)
                if d:
                    self.apply(conversation_id, conv["owner_epoch"], replace(d, unsure_count=view.unsure_count))
        except conversations.Busy:
            return  # an answer is on its way, and it comes in the new language or the customer writes again

    def opt_out(self, conversation_id: UUID, by: str) -> TurnResult:
        return stop.opt_out(self, conversation_id, by)

    def override_stop(self, conversation_id: UUID, by: str, seen: int | None = None) -> bool:
        with self.ctx.db.tx() as conn:
            return conversations.override_stop(conn, conversation_id, by, self.ctx.clock.now(), seen)

    def resume(self, conversation_id: UUID) -> None:
        reminders.resume(self, conversation_id)

    def result_words(self, conn: Connection, conversation_id: UUID, op: str, body: dict) -> str:
        """The bot's own sentence for a recorded change, for an operator to send."""
        conv, ndr = conversations.get(conn, conversation_id), conversations.ndr_of(conn, conversation_id)
        facts, link = self._facts(conv, ndr), (conv["shipment"] or {}).get("payment_link")
        say = engine.result_words(op, body, link, facts.cod, booked=bool(conv["outcome"]))
        return "\n".join(templates.line(conv["language"], s.key, facts, s.params) for s in say)

    def on_write_settled(self, conversation_id: UUID, result: WriteResult) -> None:
        """The recovery job finished a write. The courier part has already moved the chat; tell the customer."""
        if self._not_told(conversation_id, result) is None:
            return
        try:
            with self.lease(conversation_id, 10):
                event = self._not_told(conversation_id, result)  # somebody may have told them while we waited
                if event:
                    self._run(conversation_id, event, time.monotonic() + 20, told=told_as(result))
        except conversations.Busy:  # without its turn, this message could cross the answer of the other one
            now = self.ctx.clock.now()
            with self.ctx.db.tx() as conn:
                jobs.schedule(
                    conn, "tell_result", now + TELL_AGAIN, conversation_id, result.write_id, priority=1
                )

    def _not_told(self, conversation_id: UUID, result: WriteResult) -> Written | None:
        with self.ctx.db.tx() as conn:
            w = conn.execute(
                """SELECT w.op, w.body, c.draft FROM tms_write w JOIN conversation c ON c.id = w.conversation_id
                   WHERE w.id = %s AND c.id = %s""",
                (result.write_id, conversation_id),
            ).fetchone()
        if not w or w["op"] == "opt_out" or w["draft"].get("told") == told_as(result):
            return None
        return Written(w["op"], w["body"], result)

    def _tell_result(self, job: dict) -> None:
        with self.ctx.db.tx() as conn:
            conv = conversations.get(conn, job["conversation_id"])
            w = conn.execute("SELECT * FROM tms_write WHERE id = %s", (job["write_id"],)).fetchone()
        self.on_write_settled(conv["id"], result_of(conv, w))

    def router(self) -> APIRouter:
        @asynccontextmanager
        async def lifespan(_) -> AsyncIterator[None]:
            await run_in_threadpool(reminders.ensure_scheduled, self.ctx)  # the app has opened the database by now
            yield

        router = APIRouter(lifespan=lifespan)
        router.include_router(chat_routes.build(self.ctx))
        if self.ctx.settings.eval_enabled:
            router.include_router(eval_routes.build(self.ctx))
        if self.ctx.settings.reviewer_login:
            router.include_router(reviewer.build(self.ctx))
        return router

    def job_handlers(self) -> dict:
        return {
            **reminders.handlers(self),
            "stop_popup": lambda job: stop.popup_over(self, job),
            "call_watch": self._watch_call,
            "finish_message": self._finish_message,
            "tell_result": self._tell_result,
        }

    def _finish_message(self, job: dict) -> datetime | None:
        """The app stopped after it had saved a message and before it had answered. One message at a time."""
        cid, now = job["conversation_id"], self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv, left = conversations.get(conn, cid), readings.unfinished(conn, cid)
        if conv["suppressed"] or not left:
            return None
        row = left[0]
        if now < self._answer_by(row["created_at"]):  # its turn may still be running
            return self._answer_by(row["created_at"])
        try:
            if row["passed"]:
                self._passed(conv, row)
            else:
                self._handle(conv, row, time.monotonic() + JOB_TURN_S, patient=True)
        except conversations.Busy:
            return now + timedelta(seconds=30)
        return now if len(left) > 1 else None

    def _passed(self, conv: dict, row: dict) -> None:
        """The bot has answered a later message, so an answer to this one would only confuse. A STOP still counts,
        and one that is only a maybe goes to a person."""
        reading = self._read(conv, row)
        if reading["stop_hint"] and reading["status"] != "stop":
            reading = {**reading, "status": "pause"}
        if stop.gate(self, conv["id"], reading, row["id"]) is None:
            with self.ctx.db.tx() as conn:
                readings.finish(conn, row["id"], "none")

    def _answer_by(self, saved: datetime) -> datetime:
        """No turn takes longer than this."""
        s = self.ctx.settings
        return saved + timedelta(seconds=max(s.turn_deadline_s, s.hook_deadline_s) + 10)

    def _watch_call(self, job: dict) -> datetime | None:
        """Looks at a call every few seconds until it is over. A missed one gets a line in the chat, so the
        customer knows that somebody will write."""
        cid, now = job["conversation_id"], self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            state = conversations.watch_call(conn, cid, now)
            if state == "missed":
                lang = conversations.get(conn, cid)["language"]
                text = templates.handover(lang, "page_call_missed", self.ctx.settings.desk_hours)
                messages.send(conn, cid, text, now, template_id="call_missed", language=lang)
        return now + calls.WATCH if state == "open" else None

    # ---- 1. Saving
    def _save(
        self, cid: UUID, text: str, client_id: str | None, seen: int | None = None
    ) -> tuple[dict, bool, dict]:
        """Returns (message row, True if new, the chat). Over a limit only a STOP is saved."""
        if len(text) > limits.MAX_TEXT:
            refusal = limits.too_long()
        else:
            try:
                return self._store(cid, text, client_id, limits.PER_MINUTE, seen)
            except messages.TooMany:
                refusal = limits.too_many()
        if not self.says_stop(cid, text):
            raise refusal
        return self._store(cid, text, client_id, seen=seen)

    def _store(
        self,
        cid: UUID,
        text: str,
        client_id: str | None,
        per_minute: int | None = None,
        seen: int | None = None,
    ):
        with self.ctx.db.tx() as conn:
            now = self.ctx.clock.now()
            row, new = messages.save_customer(conn, cid, clean(text), now, client_id, per_minute, seen)
            conv = conversations.get(conn, cid)
            if new and not conv["suppressed"]:
                readings.expect(conn, cid, self._answer_by(now))
            return row, new, conv

    def says_stop(self, cid: UUID, text: str) -> bool:
        """A STOP, or maybe one, that is not known yet. Of a text that is too long both ends are read."""
        with self.ctx.db.tx() as conn:
            conv = conversations.get(conn, cid)
        n = limits.READ_MAX
        parts = (text,) if len(text) <= limits.MAX_TEXT else (text[:n], text[-n:])
        found = [self.ctx.reader.read(clean(part), None, conv["language"]) for part in parts if not words.named_language(part)]
        maybe = not conv["stop_check"] and any(r["stop_hint"] for r in found)
        return not conv["suppressed"] and (maybe or any(r["status"] == "stop" for r in found))

    # ---- 2. Reading
    def _read(self, conv: dict, row: dict) -> Reading:
        """Reads the message against the question that is open now. While a person runs the chat, the customer is
        answering them, so our old question is left out."""
        q = Question.from_json(conv["open_question"]) if conv["owner"] == "bot" else None
        with self.ctx.db.tx() as conn:
            p = proposals.current(conn, conv["id"])
            ndr = conversations.ndr_of(conn, conv["id"])
        brand = self.ctx.brands.get(ndr["brand"])
        if len(row["body"]) > limits.READ_MAX:
            q = None
        text, today = private.without(row["body"]), india_date(row["created_at"])
        picked = templates.option_number(text, q) or (spoken.option_number(text) if q and q.options else None)
        if picked:
            text = str(picked)
        elif q and q.options and spoken.no_such_line(text, len(q.options)):
            text = f"option {spoken.no_such_line(text, len(q.options))}"
        elif not (q and q.kind == "address"):
            text = spoken.with_weekdays(text, today, len(q.options) if q else 0)
        asked = questions.to_asked(q, today, p["op"] if p else None, text)
        reading = self.ctx.reader.read(text, asked, conv["language"])
        if words.wants_call_first(row["body"]) and not (reading["stop_hint"] or reading["status"] in ("stop", "pause")):
            reading = self._read_rest(words.without_call_first(text), asked, conv["language"], reading)
        if len(text) > limits.READ_MAX:
            reading = self._read_long(text, conv["language"], reading)
        if reading["status"] == "pause" and words.is_thanks(
            text
        ):  # the reader takes a Tamil thank-you for a STOP
            reading = {**reading, "status": "ok", "acts": ["off_topic"], "stop_hint": False, "why": "thanks"}
        named = words.named_language(row["body"])
        if named:
            reading = {
                **reading, "status": "ok", "acts": ["off_topic"], "choice": None, "stop_hint": False, "why": "language",
                "language": named,
            }  # fmt: skip
        if reading["language"] == conv["language"] == "en" and not named and not ndr["preferred_language"]:
            reading = {
                **reading,
                "language": words.roman_language(row["body"]) or "en",
            }  # "kal shaam" is Hinglish
        language = reading["language"] if reading["language"] in brand.languages else conv["language"]
        with self.ctx.db.tx() as conn:
            switch = language != conv["language"] and self._new_language(conn, conv, row, ndr, reading)
            readings.save(conn, row["id"], conv["id"], row["body"], asked, reading, self.ctx.clock.now())
            if switch:
                conversations.update(conn, conv["id"], language=language)
        return reading

    def _read_rest(self, text: str, asked: dict | None, language: str, whole: Reading) -> Reading:
        """ "Tomorrow evening, and call me before coming": the wish is known, so only the rest is read."""
        if re.search(r"[^\W_]", text):
            return self.ctx.reader.read(text, asked, language)
        return {**whole, "status": "ok", "acts": [], "choice": None, "day": None, "slot": None, "address": None,
                "why": "call_first"}  # fmt: skip

    def _read_long(self, text: str, language: str, whole: Reading) -> Reading:
        """More than the reader understands. It is read in parts, only to find a STOP. A clear one counts anywhere, and a
        mere hint at the start or the end, where people say what they want. Without one a person reads it, and the
        customer hears that."""
        parts = limits.parts(text)
        found = [self.ctx.reader.read(part, None, language) for part in parts]
        for r in found:
            if r["status"] == "stop":
                return {**r, "status": "pause", "acts": [], "stop_hint": True, "why": "too_long"}
        if any(r["stop_hint"] or r["status"] == "pause" for r in (found[0], found[-1])):
            return whole
        return {**whole, "status": "unsure", "acts": [], "stop_hint": False, "why": "too_long"}

    def _new_language(self, conn: Connection, conv: dict, row: dict, ndr: dict, reading: Reading) -> bool:
        """Is this message enough to change the chat's language? Hindi or Tamil letters are. In our own letters one
        message can mislead: an address is full of English words, and other languages look like Hinglish. So it takes
        an everyday word of the new language, or two messages in a row, or the first message of a customer whose
        language nobody told us."""
        if reading["language"] in ("hi", "ta") or reading["why"] == "language":
            return True
        if reading["status"] == "stop":  # after a STOP there is no second one
            return True
        if words.roman_language(row["body"]) == reading["language"]:
            return True
        if "fix_address" in reading["acts"] or reading["status"] != "ok":
            return False
        last = conn.execute(
            """SELECT r.language FROM message_reading r JOIN message m ON m.id = r.message_id
               WHERE m.conversation_id = %s AND m.seq < %s ORDER BY m.seq DESC LIMIT 1""",
            (conv["id"], row["seq"]),
        ).fetchone()
        if last is None:
            return not ndr["preferred_language"]
        return last["language"] == reading["language"]

    # ---- 7. One turn at a time
    def _turn(self, seen: dict, row: dict, reading: Reading, deadline: float, patient: bool) -> TurnResult:
        cid, key = seen["id"], (seen["id"], " ".join(row["body"].casefold().split()))
        with self._guard:
            running = self._running.get(key)
            if running is None:
                mine = self._running[key] = Running()
        if running is not None:
            running.done.wait(max(0.0, deadline - time.monotonic()))
            if patient and running.result is None:
                raise conversations.Busy
            return replace(running.result or self._busy(cid, heard=(row, reading)), action_taken="none")
        try:
            with self.lease(cid, deadline - time.monotonic()):
                with self.ctx.db.tx() as conn:
                    conv, done = conversations.get(conn, cid), readings.finished(conn, row["id"])
                    wrote = None if done else self._wrote(conn, conv, row["seq"])
                if (
                    done or wrote and conv["draft"].get("told") == told_as(wrote.result)
                ):  # somebody was faster
                    mine.result = self._answer(cid, row)
                    return mine.result
                if wrote:
                    mine.result = self._run(cid, wrote, deadline, told_as(wrote.result), row["id"])
                    return mine.result
                if any(
                    conv[k] != seen[k] for k in ("open_question", "owner_epoch", "stop_check", "suppressed")
                ):
                    if conv["suppressed"]:
                        return TurnResult([], conv["phase"])
                    reading = self._read(conv, row)
                    mine.result = stop.gate(self, cid, reading, row["id"])
                    if mine.result is not None:
                        return mine.result
                heard = Heard(
                    reading, row["seq"], india_date(row["created_at"]), self._not_ordered(cid, row, reading),
                    house.unit(row["body"]), serious.kind(row["body"]),
                    serious.is_it_real(row["body"]) or reading["why"] == "who_are_you",
                    bot=serious.is_it_a_bot(row["body"]), stale=self._stale(row), wants_link=words.wants_link(row["body"]), why=words.asks_why(row["body"]),
                    call_first=words.wants_call_first(row["body"]),
                )  # fmt: skip
                self._look_after_the_slot(conv, deadline)
                mine.result = self._run(cid, heard, deadline, answers=row["id"])
        except conversations.Busy:
            if patient:
                raise
            mine.result = self._busy(cid, heard=(row, reading))
        finally:
            with self._guard:
                self._running.pop(key, None)
            mine.done.set()
        return mine.result

    def _stale(self, row: dict) -> bool:
        """The page showed an older question when this was sent: a second tab, or a tap that crossed our answer."""
        if row["seen_seq"] is None:
            return False
        with self.ctx.db.tx() as conn:
            newer = conn.execute(
                """SELECT 1 FROM message WHERE conversation_id = %s AND sender = 'bot' AND options IS NOT NULL
                     AND seq > %s AND seq < %s LIMIT 1""",
                (row["conversation_id"], row["seen_seq"], row["seq"]),
            ).fetchone()
        return newer is not None

    def lease(self, conversation_id: UUID, wait_s: float):
        """Waits up to `wait_s` for the chat, and holds it longer than one turn can take."""
        wait_s = max(0.0, wait_s)
        hold_s = max(40.0, wait_s + 15)
        return conversations.lease(self.ctx.db, self.ctx.clock, conversation_id, uuid4().hex, wait_s, hold_s)

    def _busy(
        self, conversation_id: UUID, key: str = "busy", heard: tuple[dict, Reading] | None = None
    ) -> TurnResult:
        """While a change is being confirmed, the customer is not asked to write again. So a wish for a person in the
        message that was `heard` is kept until the result is known."""
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, conversation_id)
            if heard and conv["phase"] == "WRITING":
                kind = serious.kind(heard[0]["body"])
                if kind or "ask_human" in heard[1]["acts"]:
                    conversations.remember_person(conn, conv, "serious" if kind else "asked_human", kind)
                elif words.wants_call_first(heard[0]["body"]):
                    conversations.update(conn, conversation_id, draft=conv["draft"] | {"call_first": True})
        d = Decision(conv["phase"], (engine.S("still_writing" if conv["phase"] == "WRITING" else key),))
        sent = self._send_only(conversation_id, conv["owner_epoch"], d)
        return TurnResult([sent] if sent else [], conv["phase"])

    def _wrote(self, conn: Connection, conv: dict, seq: int) -> Written | None:
        """What this yes has already changed at the TMS. The app stopped before it could say so."""
        w = conn.execute(
            """SELECT w.* FROM tms_write w JOIN proposal p ON p.id = w.proposal_id
               WHERE w.conversation_id = %s AND p.confirmed_by = %s AND w.state IN ('succeeded','rejected')""",
            (conv["id"], f"message:{seq}"),
        ).fetchone()
        if not w:
            return None
        return Written(w["op"], w["body"], result_of(conv, w))

    def _again(self, conv: dict, row: dict, deadline: float) -> TurnResult:
        """The page sent the same message twice. It gets the answer to the first one, now if there was none."""
        with self.ctx.db.tx() as conn:
            done = readings.finished(conn, row["id"])
        return self._answer(conv["id"], row) if done else self._handle(conv, row, deadline, again=True)

    def _answer(self, conversation_id: UUID, row: dict) -> TurnResult:
        """What was said after this message, up to the customer's next one."""
        with self.ctx.db.tx() as conn:
            conv = conversations.get(conn, conversation_id)
            rows = conn.execute(
                """SELECT seq, body, options FROM message m WHERE conversation_id = %s AND seq > %s
                     AND sender <> 'customer' AND NOT EXISTS (SELECT 1 FROM message c WHERE c.sender = 'customer'
                       AND c.conversation_id = m.conversation_id AND c.seq > %s AND c.seq < m.seq) ORDER BY seq""",
                (conversation_id, row["seq"], row["seq"]),
            ).fetchall()
        return TurnResult([BotMessage(r["seq"], r["body"], r["options"]) for r in rows], conv["phase"])

    # ---- 8. Decide, act, decide again
    def _run(
        self,
        cid: UUID,
        event: engine.Event,
        deadline: float,
        told: str | None = None,
        answers: UUID | None = None,
    ) -> TurnResult:
        """`answers` is the message this is the answer to. It counts as answered once the answer is saved."""
        epoch, draft = None, None
        while True:
            with self.ctx.db.tx() as conn:
                conv = conversations.get(conn, cid)
                view = self.view(conn, conv)
            if (
                conv["owner"] != "bot"
                or conv["suppressed"]
                or conv["stop_check"]
                and not isinstance(event, Written)
            ):
                return TurnResult([], conv["phase"])  # a person or a STOP came first
            epoch = conv["owner_epoch"] if epoch is None else epoch
            if draft is not None:  # somebody may have asked for a person since this turn began
                kept = {k: x for k, x in conv["draft"].items() if k in ("wants_person", "call_first")}
                view = replace(view, draft=draft | kept)
            d = engine.decide(view, event)
            if isinstance(d.action, CheckPincode):
                draft, event = d.draft, PincodeChecked(self._check_pincode(conv, d.action.pincode, deadline))
            elif isinstance(d.action, Commit):
                draft = d.draft
                event = self._commit(cid, view.proposal, event.seq, epoch, deadline)
            else:
                try:
                    return self.apply(cid, epoch, d, told=told, answers=answers)
                except proposals.WriteInProgress:
                    return self._busy(cid, "still_writing")

    def _check_pincode(self, conv: dict, pincode: str, deadline: float):
        try:
            return self.ctx.courier.check_pincode(conv["tenant_ref"], pincode, deadline, conv["id"])
        except CourierDown, NotFound:
            return None

    def _commit(self, cid: UUID, proposal: dict, seq: int, epoch: int, deadline: float) -> Written:
        with self.ctx.db.tx() as conn:
            events.record(conn, "customer_yes", self.ctx.clock.now(), cid, actor="customer", seq=seq)
        result = self.ctx.courier.commit(proposal["id"], f"message:{seq}", epoch, deadline)
        if result.state == "refused" and result.code in engine.SETTLED_ELSEWHERE:
            self._read_again(cid, deadline)
        return Written(proposal["op"], proposal["payload"], result)

    def _look_after_the_slot(self, conv: dict, deadline: float) -> None:
        """The booked time has passed. Read the parcel once more, so that the bot and the desk know how it stands."""
        with self.ctx.db.tx() as conn:
            over = engine.slot_over(self.view(conn, conversations.get(conn, conv["id"])))
        if over:
            self._read_again(conv["id"], deadline)

    def _read_again(self, cid: UUID, deadline: float) -> None:
        """The parcel was settled outside this chat, so the customer is told what is recorded now."""
        with self.ctx.db.tx() as conn:
            conv = conversations.get(conn, cid)
        try:
            ship = self.ctx.courier.get_shipment(conv["tenant_ref"], conv["awb"], deadline)
        except CourierDown, NotFound:
            return
        with self.ctx.db.tx() as conn:
            settled, now = reminders.settled_phase(ship.to_json()), conversations.lock(conn, cid)["phase"]
            reminders.save_shipment(conn, cid, ship, self.ctx.clock.now())
            conversations.update(conn, cid, phase=settled if settled in BY_COURIER else now)

    # ---- 9. Save the new state and send, in one transaction
    def apply(
        self,
        cid: UUID,
        epoch: int,
        d: Decision,
        only_in: str | None = None,
        told: str | None = None,
        reminder: bool = False,
        answers: UUID | None = None,
    ) -> TurnResult:
        with self.ctx.db.tx() as conn:
            result = self._apply(conn, cid, epoch, d, only_in, told, reminder)
            if answers:
                readings.finish(conn, answers, result.action_taken)
        return result

    def _apply(
        self, conn: Connection, cid: UUID, epoch: int, d: Decision, only_in: str | None, told: str | None, reminder: bool
    ) -> TurnResult:  # fmt: skip
        now = self.ctx.clock.now()
        conv = conversations.lock(conn, cid, person=d.opted_out)
        if d.opted_out:
            stop.silence(self.ctx, conn, cid, "tms")
            return TurnResult([], "OPTED_OUT", d.taken)
        if conv["suppressed"] or conv["owner"] != "bot" or conv["owner_epoch"] != epoch:
            return TurnResult([], conv["phase"])  # the chat changed hands: drop the draft
        if reminder and reminders.customer_was_last(conn, cid):  # they wrote just now: their turn answers them
            return TurnResult([], conv["phase"])
        if conv[
            "stop_check"
        ]:  # a "maybe STOP" arrived meanwhile. A finished write may have closed its handoff
            handoffs.open(conn, cid, "stop_check", now)
            return TurnResult([], "NEEDS_DESK")
        if only_in and conv["phase"] != only_in or d.phase == "WRITING" and conv["phase"] != "WRITING":
            wish = d.draft.get("wants_person")
            if wish and not conv["draft"].get("wants_person"):  # the result came first
                conversations.remember_person(conn, conv, wish["reason"], wish["about"])
            return TurnResult([], conv["phase"])  # somebody else already did this
        question, proposal = d.question, None
        if d.propose:
            proposal = proposals.create(conn, cid, *d.propose, "customer", now)
            question = replace(question, proposal_id=proposal["id"])
        elif not (question and question.proposal_id):
            proposals.void_current(conn, cid)
        fields = {
            "open_question": question.to_json() if question else None,
            "draft": d.draft | ({"told": told} if told else {}), "unsure_count": d.unsure_count,
        }  # fmt: skip
        if d.phase not in (*BY_COURIER, "NEEDS_DESK"):
            fields |= {"phase": d.phase}
            if not d.draft.get("wants_person"):  # the bot carries on, so the desk need not
                fields |= {"desk_reason": None}
                handoffs.close(conn, cid, now)
        conversations.update(conn, cid, **fields)
        sent = self._say(conn, conv, epoch, replace(d, question=question))
        if proposal and sent:
            proposals.mark_read_back(conn, proposal["id"], sent.seq)
            op, version = proposal["op"], proposal["version"]
            events.record(conn, "read_back", now, cid, op=op, version=version, seq=sent.seq)
        if conv["first_contact_at"] is None and sent:
            conversations.update(conn, cid, first_contact_at=now)
            jobs.cancel(conn, cid, ("first_contact",))
            events.record(conn, "first_contact", now, cid, seq=sent.seq)
        if reminder and sent:
            conversations.update(conn, cid, reminder_sent_at=now)
            events.record(conn, "reminder_sent", now, cid, seq=sent.seq)
        if d.desk:
            handoffs.open(conn, cid, d.desk, now, about=d.about if d.desk == "serious" else None)
        if d.also:
            handoffs.open(conn, cid, d.also, now, about=d.about if d.also == "serious" else None)
        if d.stop_check:
            stop.flag(conn, cid, now)
        reminders.set_timer(self.ctx, conn, cid, sent is not None)
        phase = conversations.get(conn, cid)["phase"]
        return TurnResult([sent] if sent else [], phase, d.taken if sent or not d.say else "none")

    def _say(self, conn: Connection, conv: dict, epoch: int, d: Decision) -> BotMessage | None:
        if not d.say:
            return None
        ndr = conversations.ndr_of(conn, conv["id"])
        facts, langs = self._facts(conv, ndr), self._languages(conv, ndr)
        text, options = templates.render(langs, d.say, d.question, facts)
        # A line that promises a person gives the whole message its name: the desk owes an answer from then on
        promise = next((s.key for s in d.say if s.key in conversations.PROMISES), None)
        name = "read_back" if d.propose else promise or d.say[0].key
        now = self.ctx.clock.now()
        return messages.send(conn, conv["id"], text, now, expected_epoch=epoch, template_id=name,
                             language=langs[0], options=options)  # fmt: skip

    def _send_only(self, cid: UUID, epoch: int, d: Decision) -> BotMessage | None:
        """A line that changes nothing else about the chat."""
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, cid)
            return None if conv["stop_check"] else self._say(conn, conv, epoch, d)

    # ---- What the engine and the templates may know
    def view(self, conn: Connection, conv: dict) -> View:
        ndr = conversations.ndr_of(conn, conv["id"])
        p = proposals.current(conn, conv["id"])
        ship, s = conv["shipment"] or {}, self.ctx.settings
        mode = ship.get("payment_mode") or ndr["payment_mode"] or "COD"
        settled = conv["phase"] in ("BOOKED", "RETURNING") or bool(conv["outcome"])
        # The desk only has to pass on a wish for a call. For the customer nothing changed, so the bot still answers
        booked = conv["desk_reason"] == "call_first" and conv["outcome"] == "booked"
        worth = max(ndr["cod_amount"] or 0, ship.get("cod_amount") or 0)  # all we ever know about the price
        stuck = conn.execute(
            """SELECT 1 FROM tms_write WHERE tenant_ref = %s AND awb = %s AND op <> 'opt_out'
                 AND state = 'needs_human' LIMIT 1""",
            (conv["tenant_ref"], conv["awb"]),
        ).fetchone()
        return View(
            phase="BOOKED" if booked else conv["phase"], now=self.ctx.clock.now(), starts=s.slot_starts,
            desk_reason=None if booked else conv["desk_reason"], costly=0 < s.return_person_from <= worth,
            question=Question.from_json(conv["open_question"]), draft=conv["draft"],
            proposal=p if p and p["status"] == "read_back" else None, unsure_count=conv["unsure_count"],
            reason_code=ndr["reason_code"] or "", allowed=self.ctx.brands.get(ndr["brand"]).allowed_actions,
            cod=mode == "COD", link=ship.get("payment_link"), link_sent=mode == "PREPAID_PENDING",
            recorded=self._recorded(conn, conv, ship) if settled else None,
            held=conv["phase"] == "NEEDS_DESK" and stop.held(conn, conv["id"]), ask_only=s.reader_mode == "ask_only",
            stuck=stuck is not None,
        )  # fmt: skip

    def _recorded(self, conn: Connection, conv: dict, ship: dict) -> dict | None:
        """What the TMS has now: our own last confirmed write, or else the last shipment read."""
        if conv["phase"] == "RETURNING":
            return {"op": "rto"}
        w = conn.execute(
            """SELECT p.payload, w.settled_at FROM proposal p LEFT JOIN tms_write w ON w.proposal_id = p.id
               WHERE p.conversation_id = %s AND p.status = 'committed' AND p.op = 'reattempt'
               ORDER BY p.version DESC LIMIT 1""",
            (conv["id"],),
        ).fetchone()
        newer = w and w["settled_at"] and conv["shipment_at"] and conv["shipment_at"] > w["settled_at"]
        read = ship.get("next_attempt")
        found = w["payload"] if w and not (newer and read) else read
        return (
            {"op": "reattempt", "date": date.fromisoformat(found["date"]), "slot": found["slot"]}
            if found
            else None
        )

    def _facts(self, conv: dict, ndr: dict) -> templates.Facts:
        ship, brand = conv["shipment"] or {}, self.ctx.brands.get(ndr["brand"])
        return templates.Facts(
            brand=ndr["brand"] or "", item=(ndr["item_name"] or "") if brand.show_item else "",
            last4=conv["awb"][-4:], amount=ship.get("cod_amount", ndr["cod_amount"]) or 0,
            cod=(ship.get("payment_mode") or ndr["payment_mode"] or "COD") == "COD", tone=brand.tone,
            hours=self.ctx.settings.desk_hours,
        )  # fmt: skip

    def _languages(self, conv: dict, ndr: dict) -> tuple[str, ...]:
        """The chat's language. Until a customer with no known language has written, two of them."""
        if ndr["preferred_language"] or conv["last_customer_message_at"] or conv["draft"].get("language"):
            return (conv["language"],)
        tamil = ((ndr["address"] or {}).get("city") or "").strip().lower() in TAMIL_CITIES
        allowed = self.ctx.brands.get(ndr["brand"]).languages
        return tuple(x for x in ("en", "ta" if tamil else "hi") if x in allowed) or (conv["language"],)

    def _not_ordered(self, cid: UUID, row: dict, reading: Reading) -> bool:
        """The customer's own words decide. For a picked number there are none, so the courier's note does."""
        if questions.says_not_ordered(row["body"]):
            return True
        if reading["choice"] is None:
            return False
        with self.ctx.db.tx() as conn:
            return "not ordered" in (conversations.ndr_of(conn, cid)["courier_remark"] or "").lower()


def result_of(conv: dict, w: dict) -> WriteResult:
    """The result of a settled write, from its saved row. One that needs a person has no known result."""
    link = (conv["shipment"] or {}).get("payment_link") if w["op"] == "payment_mode" else None
    state = w["state"] if w["state"] in ("succeeded", "rejected") else "unknown"
    return WriteResult(state, w["error_code"], link, w["id"])


def told_as(result: WriteResult) -> str:
    """Saved in the draft once the customer has heard of this result, so nobody tells them twice."""
    return f"{result.write_id}:{result.state}"


def india_date(at) -> date:
    return at.astimezone(IST).date()


def clean(text: str) -> str:
    """Postgres refuses these characters, and no customer means them. A text that is too long loses its middle, so
    that a STOP at the end is still there for the person who looks at it."""
    text = text.replace("\x00", "").encode("utf-8", "ignore").decode()
    if len(text) <= limits.MAX_TEXT:
        return text
    return f"{text[: limits.MAX_TEXT - limits.READ_MAX - 3]}...{text[-limits.READ_MAX :]}"
