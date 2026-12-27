"""One customer message, step by step: docs/system-design.md, section 8. The step numbers below are its steps."""

import threading
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter
from psycopg import Connection

from chat import (
    chat_routes,
    engine,
    eval_routes,
    questions,
    readings,
    reminders,
    spoken,
    stop,
    templates,
    words,
)
from chat.engine import CheckPincode, Commit, Decision, Heard, PincodeChecked, View, Written
from core import calls, conversations, events, handoffs, jobs, messages, proposals
from core.clock import IST
from core.types import BotMessage, CourierDown, NotFound, Question, Reading, TurnResult, WriteResult

BY_COURIER = ("WRITING", "BOOKED", "RETURNING")  # only the courier part moves a chat into these
MAX_TEXT = 4000
TAMIL_CITIES = ("chennai", "coimbatore")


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
            conv = conversations.lock(conn, conversation_id)
            if conv["phase"] != "NEW" or conv["suppressed"] or conv["owner"] != "bot":
                return TurnResult([], conv["phase"])
            if (conv["shipment"] or {}).get("opted_out"):
                stop.silence(self.ctx, conn, conversation_id, "tms")
                return TurnResult([], "OPTED_OUT")
            settled = reminders.settled_phase(conv["shipment"])
            if settled or conv["draft"].get("closed"):
                conversations.update(conn, conversation_id, phase=settled or "CLOSED_POLITELY")
                if conv["mode"] == "live":
                    return TurnResult([], settled or "CLOSED_POLITELY")
            conv = conversations.get(conn, conversation_id)
            view = self.view(conn, conv)
        d = engine.decide(view, engine.Started())
        return self.apply(conversation_id, conv["owner_epoch"], d, only_in=view.phase)

    def handle_customer_message(
        self, conversation_id: UUID, text: str, client_id: str | None = None, deadline: float | None = None
    ) -> TurnResult:
        deadline = deadline or time.monotonic() + self.ctx.settings.turn_deadline_s
        with self.ctx.db.tx() as conn:  # 1
            now = self.ctx.clock.now()
            row, new = messages.save_customer(conn, conversation_id, clean(text), now, client_id)
            conv = conversations.get(conn, conversation_id)
        if not new:
            return self._again(conversation_id, row, deadline)
        if conv["suppressed"]:
            return TurnResult([], conv["phase"])
        reading = self._read(conv, row)  # 2
        result = stop.gate(self, conversation_id, reading)  # 3 to 6
        if result is None:
            result = self._turn(conv, row, reading, deadline)
        with self.ctx.db.tx() as conn:
            readings.finish(conn, row["id"], result.action_taken)
        return result

    def opt_out(self, conversation_id: UUID, by: str) -> TurnResult:
        return stop.opt_out(self, conversation_id, by)

    def override_stop(self, conversation_id: UUID, by: str) -> bool:
        with self.ctx.db.tx() as conn:
            return conversations.override_stop(conn, conversation_id, by, self.ctx.clock.now())

    def resume(self, conversation_id: UUID) -> None:
        reminders.resume(self, conversation_id)

    def on_write_settled(self, conversation_id: UUID, result: WriteResult) -> None:
        """The recovery job finished a write. The courier part has already moved the chat; tell the customer."""
        with self.ctx.db.tx() as conn:
            w = conn.execute(
                """SELECT w.op, w.body, c.draft FROM tms_write w JOIN conversation c ON c.id = w.conversation_id
                   WHERE w.id = %s AND c.id = %s""",
                (result.write_id, conversation_id),
            ).fetchone()
        told = f"{result.write_id}:{result.state}"
        if not w or w["op"] == "opt_out" or w["draft"].get("told") == told:
            return
        event = Written(w["op"], w["body"], result)
        try:
            with self.lease(conversation_id, 10):
                self._run(conversation_id, event, time.monotonic() + 20, told=told)
        except conversations.Busy:
            self._run(conversation_id, event, time.monotonic() + 20, told=told)

    def router(self) -> APIRouter:
        router = APIRouter()
        router.include_router(chat_routes.build(self.ctx))
        if self.ctx.settings.eval_enabled:
            router.include_router(eval_routes.build(self.ctx))
        return router

    def job_handlers(self) -> dict:
        return {
            **reminders.handlers(self),
            "stop_popup": lambda job: stop.popup_over(self, job),
            "call_watch": self._watch_call,
        }

    def _watch_call(self, job: dict) -> datetime | None:
        """Looks at a call every few seconds until it is over. A missed one gets a line in the chat, so the
        customer knows that somebody will write."""
        cid, now = job["conversation_id"], self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            state = conversations.watch_call(conn, cid, now)
            if state == "missed":
                lang = conversations.get(conn, cid)["language"]
                text = templates.FILES[lang].TEXT["page_call_missed"]
                messages.send(conn, cid, text, now, template_id="call_missed", language=lang)
        return now + calls.WATCH if state == "open" else None

    # ---- 2. Reading
    def _read(self, conv: dict, row: dict) -> Reading:
        """Reads the message against the question that is open now. While a person runs the chat, the customer is
        answering them, so our old question is left out."""
        q = Question.from_json(conv["open_question"]) if conv["owner"] == "bot" else None
        with self.ctx.db.tx() as conn:
            p = proposals.current(conn, conv["id"])
            ndr = conversations.ndr_of(conn, conv["id"])
        brand = self.ctx.brands.get(ndr["brand"])
        text, today = row["body"], india_date(row["created_at"])
        picked = templates.option_number(text, q) or (spoken.option_number(text) if q and q.options else None)
        if picked:
            text = str(picked)
        elif not (q and q.kind == "address"):
            text = spoken.with_weekdays(text, today, len(q.options) if q else 0)
        asked = questions.to_asked(q, today, p["op"] if p else None, text)
        reading = self.ctx.reader.read(text, asked, conv["language"])
        if reading["status"] == "pause" and words.is_thanks(
            text
        ):  # the reader takes a Tamil thank-you for a STOP
            reading = {**reading, "status": "ok", "acts": ["off_topic"], "stop_hint": False, "why": "thanks"}
        if reading["language"] == conv["language"] == "en" and not ndr["preferred_language"]:
            reading = {
                **reading,
                "language": words.roman_language(row["body"]) or "en",
            }  # "kal shaam" is Hinglish
        language = reading["language"] if reading["language"] in brand.languages else conv["language"]
        with self.ctx.db.tx() as conn:
            readings.save(conn, row["id"], conv["id"], row["body"], asked, reading, self.ctx.clock.now())
            if language != conv["language"]:
                conversations.update(conn, conv["id"], language=language)
        return reading

    # ---- 7. One turn at a time
    def _turn(self, seen: dict, row: dict, reading: Reading, deadline: float) -> TurnResult:
        cid, key = seen["id"], (seen["id"], " ".join(row["body"].casefold().split()))
        with self._guard:
            running = self._running.get(key)
            if running is None:
                mine = self._running[key] = Running()
        if running is not None:
            running.done.wait(max(0.0, deadline - time.monotonic()))
            return replace(running.result or self._busy(cid), action_taken="none")
        try:
            with self.lease(cid, deadline - time.monotonic()):
                with self.ctx.db.tx() as conn:
                    conv = conversations.get(conn, cid)
                if any(
                    conv[k] != seen[k] for k in ("open_question", "owner_epoch", "stop_check", "suppressed")
                ):
                    if conv["suppressed"]:
                        return TurnResult([], conv["phase"])
                    reading = self._read(conv, row)
                    mine.result = stop.gate(self, cid, reading)
                    if mine.result is not None:
                        return mine.result
                heard = Heard(
                    reading, row["seq"], india_date(row["created_at"]), self._not_ordered(cid, row, reading)
                )
                mine.result = self._run(cid, heard, deadline)
        except conversations.Busy:
            mine.result = self._busy(cid)
        finally:
            with self._guard:
                self._running.pop(key, None)
            mine.done.set()
        return mine.result

    def lease(self, conversation_id: UUID, wait_s: float):
        """Waits up to `wait_s` for the chat, and holds it longer than one turn can take."""
        wait_s = max(0.0, wait_s)
        hold_s = max(40.0, wait_s + 15)
        return conversations.lease(self.ctx.db, self.ctx.clock, conversation_id, uuid4().hex, wait_s, hold_s)

    def _busy(self, conversation_id: UUID, key: str = "busy") -> TurnResult:
        with self.ctx.db.tx() as conn:
            conv = conversations.get(conn, conversation_id)
        d = Decision(conv["phase"], (engine.S("still_writing" if conv["phase"] == "WRITING" else key),))
        sent = self._send_only(conversation_id, conv["owner_epoch"], d)
        return TurnResult([sent] if sent else [], conv["phase"])

    def _again(self, conversation_id: UUID, row: dict, deadline: float) -> TurnResult:
        """The page sent the same message twice. Gives back what was said in answer to the first one."""
        with self._guard:
            running = self._running.get((conversation_id, " ".join(row["body"].casefold().split())))
        if running:
            running.done.wait(max(0.0, deadline - time.monotonic()))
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
    def _run(self, cid: UUID, event: engine.Event, deadline: float, told: str | None = None) -> TurnResult:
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
            d = engine.decide(replace(view, draft=draft) if draft is not None else view, event)
            if isinstance(d.action, CheckPincode):
                draft, event = d.draft, PincodeChecked(self._check_pincode(conv, d.action.pincode, deadline))
            elif isinstance(d.action, Commit):
                event = self._commit(cid, view.proposal, event.seq, epoch, deadline)
            else:
                if isinstance(event, Written) and event.result.state == "succeeded":
                    self._remember(cid, event)
                try:
                    return self.apply(cid, epoch, d, told=told)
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

    def _read_again(self, cid: UUID, deadline: float) -> None:
        """The parcel was settled outside this chat, so the customer is told what is recorded now."""
        with self.ctx.db.tx() as conn:
            conv = conversations.get(conn, cid)
        try:
            ship = self.ctx.courier.get_shipment(conv["tenant_ref"], conv["awb"], deadline)
        except CourierDown, NotFound:
            return
        with self.ctx.db.tx() as conn:
            phase = reminders.settled_phase(ship.to_json()) or conversations.lock(conn, cid)["phase"]
            reminders.save_shipment(conn, cid, ship, self.ctx.clock.now())
            conversations.update(conn, cid, phase=phase)

    def _remember(self, cid: UUID, e: Written) -> None:
        """Keeps our copy of the shipment in step with a write, so later answers are right without a new read."""
        changes = {
            "reattempt": {"status": "REATTEMPT_SCHEDULED", "next_attempt": e.payload},
            "rto": {"status": "RTO_CONFIRMED"},
            "payment_mode": {"payment_mode": "PREPAID_PENDING", "payment_link": e.result.payment_link},
        }.get(e.op, {})
        with self.ctx.db.tx() as conn:
            ship = conversations.lock(conn, cid)["shipment"] or {}
            if e.op == "address":
                changes = {"address": (ship.get("address") or {}) | e.payload}
            conversations.update(conn, cid, shipment=ship | changes)

    # ---- 9. Save the new state and send, in one transaction
    def apply(
        self,
        cid: UUID,
        epoch: int,
        d: Decision,
        only_in: str | None = None,
        told: str | None = None,
        reminder: bool = False,
    ) -> TurnResult:
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, cid)
            if d.opted_out:
                stop.silence(self.ctx, conn, cid, "tms")
                return TurnResult([], "OPTED_OUT", d.taken)
            if conv["suppressed"] or conv["owner"] != "bot" or conv["owner_epoch"] != epoch:
                return TurnResult([], conv["phase"])  # the chat changed hands: drop the draft
            if conv[
                "stop_check"
            ]:  # a "maybe STOP" arrived meanwhile. A finished write may have closed its handoff
                handoffs.open(conn, cid, "stop_check", now)
                return TurnResult([], "NEEDS_DESK")
            if only_in and conv["phase"] != only_in or d.phase == "WRITING" and conv["phase"] != "WRITING":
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
                fields |= {"phase": d.phase, "desk_reason": None}
                if conv["phase"] == "NEEDS_DESK":  # the bot carries on, so the desk need not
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
                handoffs.open(conn, cid, d.desk, now)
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
        name = "read_back" if d.propose else d.say[0].key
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
        return View(
            phase=conv["phase"], now=self.ctx.clock.now(), starts=s.slot_starts, desk_reason=conv["desk_reason"],
            question=Question.from_json(conv["open_question"]), draft=conv["draft"],
            proposal=p if p and p["status"] == "read_back" else None, unsure_count=conv["unsure_count"],
            reason_code=ndr["reason_code"] or "", allowed=self.ctx.brands.get(ndr["brand"]).allowed_actions,
            cod=mode == "COD", link=ship.get("payment_link"), link_sent=mode == "PREPAID_PENDING",
            recorded=self._recorded(conn, conv, ship) if settled else None,
            held=conv["phase"] == "NEEDS_DESK" and stop.held(conn, conv["id"]), ask_only=s.reader_mode == "ask_only",
        )  # fmt: skip

    def _recorded(self, conn: Connection, conv: dict, ship: dict) -> dict | None:
        """What the TMS has now: our own last confirmed write, or else the last shipment read."""
        if conv["phase"] == "RETURNING":
            return {"op": "rto"}
        w = conn.execute(
            """SELECT payload FROM proposal WHERE conversation_id = %s AND status = 'committed' AND op = 'reattempt'
               ORDER BY version DESC LIMIT 1""",
            (conv["id"],),
        ).fetchone()
        found = w["payload"] if w else ship.get("next_attempt")
        return (
            {"op": "reattempt", "date": date.fromisoformat(found["date"]), "slot": found["slot"]}
            if found
            else None
        )

    def _facts(self, conv: dict, ndr: dict) -> templates.Facts:
        ship, brand = conv["shipment"] or {}, self.ctx.brands.get(ndr["brand"])
        return templates.Facts(
            brand=ndr["brand"] or "", item=(ndr["item_name"] or "") if brand.show_item else "",
            last4=conv["awb"][-4:], amount=ship.get("cod_amount") or ndr["cod_amount"] or 0,
            cod=(ship.get("payment_mode") or ndr["payment_mode"] or "COD") == "COD", tone=brand.tone,
        )  # fmt: skip

    def _languages(self, conv: dict, ndr: dict) -> tuple[str, ...]:
        """The chat's language. Until a customer with no known language has written, two of them."""
        if ndr["preferred_language"] or conv["last_customer_message_at"]:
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


def india_date(at) -> date:
    return at.astimezone(IST).date()


def clean(text: str) -> str:
    """Postgres refuses these characters, and no customer means them."""
    return text.replace("\x00", "").encode("utf-8", "ignore").decode()[:MAX_TEXT]
