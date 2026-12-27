"""A fake chat: fixed replies, but STOP, the pop-up and refused messages behave like the real one."""

from datetime import date

from fastapi import APIRouter

from core import conversations, dates, messages
from core.types import TurnResult


class FakeChat:
    def __init__(self, ctx):
        self.ctx = ctx
        self.settled: list = []

    def start(self, conversation_id) -> TurnResult:
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            conv = conversations.lock(conn, conversation_id)
            if conv["phase"] != "NEW":
                return TurnResult([], conv["phase"])
            sent = messages.send(
                conn, conversation_id, "Hello from the fake chat. When shall we deliver?", now
            )
            conversations.update(conn, conversation_id, phase="AWAITING_CUSTOMER", first_contact_at=now)
        return TurnResult([sent] if sent else [], "AWAITING_CUSTOMER", "answered")

    def handle_customer_message(
        self, conversation_id, text, client_id=None, deadline=None, seen=None
    ) -> TurnResult:
        now, read = self.ctx.clock.now(), self.ctx.reader.read(text)
        with self.ctx.db.tx() as conn:
            _, new = messages.save_customer(conn, conversation_id, text, now, client_id, seen=seen)
            conv = conversations.get(conn, conversation_id)
            if not new or conv["suppressed"]:
                return TurnResult([], conv["phase"])
            if read["status"] == "stop" and conv["owner"] != "bot" and conversations.override_allowed(conn):
                conversations.request_stop(conn, conversation_id, now, self.ctx.settings.stop_popup_s)
                return TurnResult([], conv["phase"], "paused")
            if read["status"] != "stop":
                sent = messages.send(
                    conn, conversation_id, "This is a fake reply.", now, expected_epoch=conv["owner_epoch"]
                )
                return TurnResult([sent] if sent else [], conv["phase"], "answered" if sent else "none")
        return self.opt_out(conversation_id, "customer")

    def opt_out(self, conversation_id, by) -> TurnResult:
        now = self.ctx.clock.now()
        with self.ctx.db.tx() as conn:
            if not conversations.suppress(conn, conversation_id, by, now, self.ctx.settings.opt_out_scope):
                return TurnResult([], "OPTED_OUT")
            sent = messages.send(conn, conversation_id, "You will not get any more messages from us.", now,
                                 template_id=messages.STOP_REPLY)  # fmt: skip
        self.ctx.courier.send_opt_out(conversation_id, 0)
        return TurnResult([sent] if sent else [], "OPTED_OUT", "opted_out")

    def override_stop(self, conversation_id, by, seen=None) -> bool:
        with self.ctx.db.tx() as conn:
            return conversations.override_stop(conn, conversation_id, by, self.ctx.clock.now(), seen)

    def resume(self, conversation_id) -> None:
        with self.ctx.db.tx() as conn:
            conversations.update(
                conn, conversation_id, phase="AWAITING_CUSTOMER", desk_reason=None, open_question=None
            )

    def on_write_settled(self, conversation_id, result) -> None:
        self.settled.append((conversation_id, result))

    def result_words(self, conn, conversation_id, op, body) -> str:
        if op == "reattempt":
            return f"Booked for {dates.label_en(date.fromisoformat(body['date']), body['slot'])}."
        return {"payment_mode": "Pay here: https://pay.example/1", "rto": "We will return it."}.get(op, "Saved.")

    def router(self) -> APIRouter:
        return APIRouter()

    def job_handlers(self) -> dict:
        return {
            "first_contact": lambda job: self.start(job["conversation_id"]) and None,
            "stop_popup": self._popup_over,
        }

    def _popup_over(self, job) -> None:
        with self.ctx.db.tx() as conn:
            waiting = conversations.get(conn, job["conversation_id"])["stop_requested_at"]
        if waiting:
            self.opt_out(job["conversation_id"], "timer")


def build(ctx) -> FakeChat:
    return FakeChat(ctx)
