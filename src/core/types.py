"""Every type two or more parts share. See docs/system-design.md, sections 6 and 7."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol, TypedDict, get_args
from uuid import UUID

from pydantic import BeforeValidator

if TYPE_CHECKING:
    from fastapi import APIRouter

Lang = Literal["en", "hi", "hinglish", "ta", "tanglish"]
Slot = Literal["morning", "afternoon", "evening"]
Mode = Literal["live", "eval", "demo"]
Op = Literal["reattempt", "address", "payment_mode", "rto", "opt_out"]
Phase = Literal[
    "NEW", "AWAITING_CUSTOMER", "COLLECTING", "AWAITING_CONFIRMATION", "WRITING", "SLOT_OFFERED",
    "BOOKED", "RETURNING", "CLOSED_POLITELY", "NEEDS_DESK", "OPTED_OUT",
]  # fmt: skip
DeskReason = Literal[
    "stop_check", "serious", "write_unknown", "write_rejected", "fixed_no_slot", "asked_human",
    "change_after_booking", "action_not_allowed", "unclear", "no_reply", "bot_failed", "not_found",
    "costly_return", "call_first", "reopened",
]  # fmt: skip
Act = Literal[
    "confirm", "deny", "request_slot", "fix_address", "pay_online", "refuse_delivery",
    "opt_out", "abuse", "ask_concession", "ask_human", "delivery_question", "off_topic",
]  # fmt: skip

LANGS: tuple[str, ...] = get_args(Lang)
SLOTS: tuple[str, ...] = get_args(Slot)
PHASES: tuple[str, ...] = get_args(Phase)
DESK_REASONS: tuple[str, ...] = get_args(DeskReason)
ACTS: tuple[str, ...] = get_args(Act)
ACT_TO_OP = {
    "request_slot": "reattempt",
    "fix_address": "address",
    "pay_online": "payment_mode",
    "refuse_delivery": "rto",
}
OPEN_WRITES = ("prepared", "sending", "unknown", "needs_human")  # while one is open, no other change may start
OP_TO_ACT = {v: k for k, v in ACT_TO_OP.items()}

# Kinds allowed in the event table. Core writes the four message kinds and handed_to_desk itself.
EVENT_KINDS = {
    "ndr_received", "write_prepared", "write_attempt", "write_result", "pincode_checked",       # courier
    "first_contact", "read_back", "customer_yes", "reminder_sent", "opted_out", "stop_check",   # chat
    "stop_requested", "stop_overridden", "stop_undone", "language_chosen",
    "customer_message", "bot_message", "operator_message", "handed_to_desk",                    # core
    "taken_over", "handed_back", "closed", "freed", "operator_action", "flagged", "labelled", "chat_opened",       # ops
    "call_started", "call_answered", "call_ended",                                              # core
    "note_added", "passed_on", "reopened", "phone_seen",
    "person_blocked", "person_admin",                                                           # ops, about no chat
}  # fmt: skip


def _whole(value: object) -> object:
    """A zero byte or half an emoji, which a phone can make by cutting a text: Postgres and JSON refuse both, and the
    message around it, perhaps a STOP, must still arrive."""
    return value.replace("\0", "").encode("utf-8", "ignore").decode() if isinstance(value, str) else value


WholeText = Annotated[str, BeforeValidator(_whole)]  # for every text that comes from outside


# ---- The reader (docs/reader.md). Plain dictionaries.
class Asked(TypedDict, total=False):
    kind: Literal["choice", "slot", "day", "confirm", "address"]
    options: list[dict]  # choice: 1 to 9 items with act, optional day and slot
    day: str
    slot: str
    pending: dict  # confirm: act, and day and slot for a delivery
    missing: list[str]  # address: any of line1, landmark, pincode


class Reading(TypedDict):
    status: Literal["ok", "unsure", "stop", "pause"]
    acts: list[str]
    day: str | None
    slot: str | None
    choice: int | None
    address: dict | None  # line1, landmark, pincode, rejected, problem
    missing: list[str]
    maybe: list[str]
    stop_hint: bool
    ai_allowed: bool
    why: str
    language: str
    model_version: str
    signals: dict


# ---- The courier system
@dataclass(frozen=True, slots=True)
class Ndr:
    ndr_id: str
    awb: str
    reason_code: str
    attempted_at: datetime
    brand: str = ""
    courier_remark: str = ""
    attempt_no: int = 1
    status: str = "open"  # open | closed
    payment_mode: str = "COD"
    cod_amount: int | float = 0  # 0: not known, or nothing to pay
    item_name: str = ""
    customer_name: str = ""
    phone: str = ""  # in memory only. Core stores a hash and the last 4 digits
    preferred_language: str | None = None
    address: dict = field(default_factory=dict)  # line1, landmark, city, pincode


@dataclass(frozen=True, slots=True)
class TimelineEntry:
    at: datetime
    code: str  # DELIVERY_FAILED, REATTEMPT_SCHEDULED, ADDRESS_UPDATED, PAYMENT_LINK_SENT, RTO_CONFIRMED, ...
    detail: str = ""  # may hold an address: mask it before showing or logging


@dataclass(frozen=True, slots=True)
class Shipment:
    awb: str
    status: str  # NDR | REATTEMPT_SCHEDULED | RTO_CONFIRMED | ...
    address: dict
    payment_mode: str  # COD | PREPAID_PENDING | ...
    opted_out: bool
    cod_amount: int | float = 0  # 0: not known, or nothing to pay
    next_attempt: dict | None = None  # date, slot
    payment_link: str | None = None
    timeline: list[TimelineEntry] = field(default_factory=list)
    read_at: datetime | None = None

    def to_json(self) -> dict:
        d = asdict(self)
        d["read_at"] = self.read_at.isoformat() if self.read_at else None
        d["timeline"] = [{"at": e.at.isoformat(), "code": e.code, "detail": e.detail} for e in self.timeline]
        return d


@dataclass(frozen=True, slots=True)
class PincodeResult:
    valid: bool
    serviceable: bool


@dataclass(frozen=True, slots=True)
class WriteResult:
    """Only `succeeded` may lead to a success message.

    rejected: the TMS said no. refused: our own check stopped it and nothing was sent.
    unknown: sent, result not known. Code `mismatch` means the TMS answered with other values.
    """

    state: Literal["succeeded", "rejected", "refused", "unknown"]
    code: str | None = None
    payment_link: str | None = None
    write_id: UUID | None = None


class CourierDown(Exception):
    """A read did not work before the deadline."""


class NotFound(Exception):
    """No such shipment, or the key was refused (`args[0]` is `awb` or `key`)."""


# ---- The chat
@dataclass(frozen=True, slots=True)
class QuestionOption:
    act: str
    date: date | None = None
    slot: str | None = None


@dataclass(frozen=True, slots=True)
class Question:
    """What the bot last asked. Saved in conversation.open_question with real dates, never day words."""

    kind: Literal["choice", "slot", "day", "confirm", "address"]
    options: tuple[QuestionOption, ...] = ()
    date: date | None = None
    slot: str | None = None
    missing: tuple[str, ...] = ()
    proposal_id: UUID | None = None  # set when the question is a read-back

    def to_json(self) -> dict:
        day = lambda d: d.isoformat() if d else None
        return {
            "kind": self.kind,
            "options": [{"act": o.act, "date": day(o.date), "slot": o.slot} for o in self.options],
            "date": day(self.date),
            "slot": self.slot,
            "missing": list(self.missing),
            "proposal_id": str(self.proposal_id) if self.proposal_id else None,
        }

    @classmethod
    def from_json(cls, d: dict | None) -> Question | None:
        if not d:
            return None
        day = lambda s: date.fromisoformat(s) if s else None
        return cls(
            kind=d["kind"],
            options=tuple(QuestionOption(o["act"], day(o.get("date")), o.get("slot")) for o in d["options"]),
            date=day(d.get("date")),
            slot=d.get("slot"),
            missing=tuple(d.get("missing") or ()),
            proposal_id=UUID(d["proposal_id"]) if d.get("proposal_id") else None,
        )


@dataclass(frozen=True, slots=True)
class BotMessage:
    seq: int
    text: str
    options: list[dict] | None = None  # buttons: {"label", "send"}. A tap sends the text in "send"


@dataclass(frozen=True, slots=True)
class TurnResult:
    messages: list[BotMessage]
    phase: str
    action_taken: str = "none"  # answered | read_back | asked_again | paused | opted_out | handed_over | none


# ---- How the parts call each other
JobHandler = Callable[[dict[str, Any]], datetime | None]  # gets the job row. Return a time to run it again


class Reader(Protocol):
    model_version: str
    fingerprint: str

    def read(self, text: str, asked: Asked | None = None, chat_language: str = "en") -> Reading: ...


class Courier(Protocol):
    """`deadline` is a time.monotonic() value. Reads raise CourierDown or NotFound; writes never raise them."""

    def get_ndr(self, tenant_ref: str, awb: str, deadline: float) -> Ndr | None: ...
    def get_shipment(self, tenant_ref: str, awb: str, deadline: float, priority: int = 1) -> Shipment: ...
    def check_pincode(
        self, tenant_ref: str, pincode: str, deadline: float, conversation_id: UUID | None = None
    ) -> PincodeResult: ...  # give the chat's id to show the check on its timeline
    def commit(
        self, proposal_id: UUID, confirmed_by: str, expected_epoch: int, deadline: float
    ) -> WriteResult: ...
    def send_opt_out(self, conversation_id: UUID, deadline: float) -> WriteResult: ...
    def recheck(
        self, write_id: UUID, by: str, deadline: float
    ) -> WriteResult: ...  # a write left for a person
    def router(self) -> APIRouter: ...
    def job_handlers(self) -> dict[str, JobHandler]: ...


class Chat(Protocol):
    def start(self, conversation_id: UUID) -> TurnResult: ...
    def handle_customer_message(
        self, conversation_id: UUID, text: str, client_id: str | None = None, deadline: float | None = None,
        seen: int | None = None,
    ) -> TurnResult: ...
    def opt_out(self, conversation_id: UUID, by: str) -> TurnResult: ...
    def override_stop(self, conversation_id: UUID, by: str, seen: int | None = None) -> bool: ...
    def resume(self, conversation_id: UUID) -> None: ...
    def on_write_settled(self, conversation_id: UUID, result: WriteResult) -> None: ...
    def result_words(self, conn: Any, conversation_id: UUID, op: str, body: dict) -> str: ...
    def router(self) -> APIRouter: ...
    def job_handlers(self) -> dict[str, JobHandler]: ...


class Console(Protocol):
    def router(self) -> APIRouter: ...
    def job_handlers(self) -> dict[str, JobHandler]: ...
