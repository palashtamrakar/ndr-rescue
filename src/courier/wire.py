"""The only file that knows the TMS's paths, field names and codes. See docs/tms-replies.md."""

import re
from datetime import UTC, datetime
from urllib.parse import quote

from core.types import Ndr, PincodeResult, Shipment, TimelineEntry

PER_PAGE = 50
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,39}")
PATHS = {
    "reattempt": "reattempt",
    "address": "address",
    "payment_mode": "payment-mode",
    "rto": "rto",
    "opt_out": "opt-out",
}
FIELDS = {
    "reattempt": ("date", "slot"),
    "address": ("line1", "landmark", "pincode"),
    "payment_mode": ("mode",),
    "rto": ("reason",),
    "opt_out": (),
}
ENTRIES = {  # the timeline entry each write leaves behind
    "reattempt": "REATTEMPT_SCHEDULED",
    "address": "ADDRESS_UPDATED",
    "payment_mode": "PAYMENT_LINK_SENT",
    "rto": "RTO_CONFIRMED",
    "opt_out": "CUSTOMER_OPTED_OUT",
}
OPEN, BOOKED, RETURNED = "NDR", "REATTEMPT_SCHEDULED", "RTO_CONFIRMED"  # Shipment.status
RETURN_REASONS = ("not_ordered", "customer_refused")
OPTED_OUT, BAD_PINCODE, NOT_SERVICEABLE = "OPTED_OUT", "BAD_PINCODE", "NOT_SERVICEABLE"


# ---- requests
def feed(page: int) -> tuple[str, dict]:
    return "/v1/ndr", {"status": "open", "page": page, "per_page": PER_PAGE}


def ndr(awb: str) -> tuple[str, dict]:
    return "/v1/ndr", {"awb": awb}


def shipment(awb: str) -> str:
    return f"/v1/shipments/{quote(awb, safe='')}"


def pincode(pin: str) -> str:
    return f"/v1/pincodes/{quote(pin, safe='')}"


def write_path(op: str, awb: str) -> str:
    return f"{shipment(awb)}/{PATHS[op]}"


def write_body(op: str, payload: dict) -> dict:
    """What we send. Saved once in tms_write.body, and every try sends the saved one."""
    return {name: payload[name] for name in FIELDS[op]}


# ---- replies
def error_code(status: int, data: object) -> str:
    """The TMS's own code, or HTTP_<status>. Anything that is not a plain code is dropped, because codes go
    into the timeline and the logs."""
    code = (
        data["error"].get("code") if isinstance(data, dict) and isinstance(data.get("error"), dict) else None
    )
    return code if isinstance(code, str) and SAFE_CODE.fullmatch(code) else f"HTTP_{status}"


def _time(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _address(d: dict | None) -> dict:
    return {k: str(v) for k, v in (d or {}).items() if k in ("line1", "landmark", "city", "pincode") and v}


def read_ndr(d: dict) -> Ndr:
    customer, items = d.get("customer") or {}, d.get("items") or []
    return Ndr(
        ndr_id=str(d["ndr_id"]),
        awb=str(d["awb"]),
        reason_code=str(d["reason_code"]),
        attempted_at=_time(d["attempted_at"]),
        brand=d.get("brand") or "",
        courier_remark=d.get("courier_remark") or "",
        attempt_no=int(d.get("attempt_no") or 1),
        status=d.get("status") or "open",  # only ?awb= sends it. The plain list is asked for open ones
        payment_mode=d.get("payment_mode") or "COD",
        cod_amount=round(d.get("cod_amount") or 0),
        item_name=(items[0].get("name") or "") if items else "",
        customer_name=customer.get("name") or "",
        phone=str(customer.get("phone") or ""),
        preferred_language=customer.get("preferred_language"),
        address=_address(d.get("address")),
    )


def read_feed(d: dict) -> tuple[list[dict], int]:
    """The rows, unread, and how many NDRs there are in all."""
    rows = d["data"]
    if not isinstance(rows, list):
        raise ValueError("feed")
    return rows, int(d["total"])


def last_page(total: int) -> int:
    return max(1, -(-total // PER_PAGE))


def read_shipment(d: dict, read_at: datetime) -> Shipment:
    return Shipment(
        awb=str(d["awb"]),
        status=str(d["status"]),
        address=_address(d.get("address")),
        payment_mode=str(d["payment_mode"]),
        opted_out=d["opted_out"] is True,
        cod_amount=round(d.get("cod_amount") or 0),
        next_attempt=d.get("next_attempt"),
        payment_link=d.get("payment_link"),
        timeline=[
            TimelineEntry(_time(e["at"]), str(e["event"]), str(e.get("detail") or "")) for e in d["timeline"]
        ],
        read_at=read_at,
    )


def read_pincode(d: dict) -> PincodeResult:
    return PincodeResult(valid=d["valid"] is True, serviceable=d["serviceable"] is True)


# ---- did our write happen?
def _same(a: object, b: object) -> bool:
    """Equal, apart from the spaces the TMS may tidy up."""
    return isinstance(a, str) and isinstance(b, str) and " ".join(a.split()) == " ".join(b.split())


def _shows(op: str, body: dict, state: dict) -> bool:
    """True if this state of the shipment has every value we sent."""
    if op == "reattempt":
        slot = state.get("next_attempt") or {}
        return (
            state.get("status") == BOOKED
            and slot.get("date") == body["date"]
            and slot.get("slot") == body["slot"]
        )
    if op == "address":
        address = state.get("address") or {}
        return all(_same(address.get(k), body[k]) for k in FIELDS["address"])
    if op == "payment_mode":
        return state.get("payment_mode") == "PREPAID_PENDING" and bool(state.get("payment_link"))
    if op == "rto":
        return state.get("status") == RETURNED
    return state.get("opted_out") is True


def confirms(op: str, awb: str, body: dict, reply: object) -> bool:
    """Judges a 2xx reply. False if anything in it differs from what we sent."""
    try:
        return isinstance(reply, dict) and reply.get("awb") == awb and _shows(op, body, reply)
    except AttributeError, KeyError, TypeError:
        return False


def keep_reply(reply: dict | Shipment) -> dict:
    """What we save of a write's reply, or of the read that proved it: no address."""
    names = ("awb", "status", "next_attempt", "payment_mode", "payment_link", "opted_out")
    get = reply.get if isinstance(reply, dict) else lambda name: getattr(reply, name)
    return {name: get(name) for name in names}


def keep_timeline(s: Shipment) -> list[dict]:
    """The timeline before a write. The address entry loses its text."""
    return [
        {
            "at": e.at.isoformat(),
            "code": e.code,
            "detail": "" if e.code == ENTRIES["address"] else e.detail,
        }
        for e in s.timeline
    ]


def landed(op: str, body: dict, s: Shipment, before: list[dict] | None) -> str:
    """Looks for our write on a fresh read. Returns `yes`, `no`, or `other` if something else happened instead,
    so our write must not be sent again. A `yes` needs a timeline entry that was not there before."""
    state = {
        "status": s.status, "next_attempt": s.next_attempt, "address": s.address, "payment_mode": s.payment_mode,
        "payment_link": s.payment_link, "opted_out": s.opted_out,
    }  # fmt: skip
    if op == "opt_out":
        return "yes" if s.opted_out else "no"
    old = sum(e["code"] == ENTRIES[op] for e in before or [])
    new = [e for e in s.timeline if e.code == ENTRIES[op]][old:]
    if op == "reattempt":
        ours = [e for e in new if e.detail == f"{body['date']} {body['slot']}"]
    elif op == "rto":
        ours = [e for e in new if e.detail == body["reason"]]
    else:
        ours = new
    if ours and _shows(op, body, state):
        return "yes"
    return "other" if new or s.status != OPEN else "no"
