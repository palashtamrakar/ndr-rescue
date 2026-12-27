"""The only file that knows the TMS's paths, field names and codes. See docs/tms-replies.md."""

import re
import unicodedata
from datetime import UTC, date, datetime
from urllib.parse import quote

from core.types import SLOTS, Ndr, PincodeResult, Shipment, TimelineEntry

PER_PAGE = 50
MOST_ROWS = 100_000  # a longer list would take hours at our call limit, so the number is surely wrong
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,39}")
HIDDEN = {*map(chr, (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200B, 0x200E, 0x200F, 0xFEFF))}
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
# The TMS says these about every try alike, so an earlier one cannot work later
ALWAYS_NO = (OPTED_OUT, BAD_PINCODE, NOT_SERVICEABLE, "NOT_FOUND", "UNAUTHORIZED")
MOST_RUPEES = 100_000_000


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


def _id(value: object) -> str:
    """A number of a parcel or a case. Anything else, such as null, is no number."""
    if isinstance(value, str | int) and not isinstance(value, bool) and str(value).strip():
        return str(value)
    raise ValueError("not a number of a parcel")


def _text(value: object, most: int = 200) -> str:
    """One clean line. Odd kinds are left out. The names of brands and items reach the customer, so line breaks and
    signs that nobody can see go: they could look like a line of ours."""
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        return ""
    clean = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(value))
    clean = " ".join("".join(c for c in clean if c not in HIDDEN).split())
    return clean if len(clean) <= most else clean[: most - 1].rstrip() + "…"


def _reason(value: object) -> str:
    """A code, also one we do not know: the words for "other" fit any. Free text may hold a phone number, so it goes."""
    code = _text(value, 80)
    return code if SAFE_CODE.fullmatch(code) else "OTHER" if code else "UNKNOWN"


def _amount(value: object) -> int | float:
    """Rupees, with paise if there are any. 0 means that we do not know one, and then none is shown."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return 0
    try:
        rupees = round(float(str(value).replace(",", "").strip()), 2)
    except ValueError, OverflowError:
        return 0
    if not 0 < rupees <= MOST_RUPEES:  # also wrong for "not a number"
        return 0
    return int(rupees) if rupees == int(rupees) else rupees


def _slot(value: object) -> dict | None:
    """The next delivery: a real date and one of our slots, or nothing."""
    if not isinstance(value, dict) or value.get("slot") not in SLOTS:
        return None
    try:
        day = date.fromisoformat(value["date"])
    except KeyError, TypeError, ValueError:
        return None
    return {"date": day.isoformat(), "slot": value["slot"]}


def _link(value: object) -> str | None:
    return value if isinstance(value, str) and len(value) <= 500 and value.isprintable() else None


def _address(d: object) -> dict:
    """The words stay as they are, because a new address is compared with what we sent."""
    d = d if isinstance(d, dict) else {}
    parts = {k: d.get(k) for k in ("line1", "landmark", "city", "pincode")}
    return {
        k: str(v).replace("\0", "")
        for k, v in parts.items()
        if v and isinstance(v, str | int) and not isinstance(v, bool)
    }


def read_ndr(d: dict) -> Ndr:
    customer = d.get("customer") if isinstance(d.get("customer"), dict) else {}
    items = d.get("items") if isinstance(d.get("items"), list) else []
    first = items[0] if items and isinstance(items[0], dict) else {}
    language, tries = customer.get("preferred_language"), d.get("attempt_no")
    return Ndr(
        ndr_id=_id(d["ndr_id"]),
        awb=_id(d["awb"]),
        reason_code=_reason(d.get("reason_code")),
        attempted_at=_time(d["attempted_at"]),
        brand=_text(d.get("brand"), 60),
        courier_remark=_text(d.get("courier_remark"), 500),
        attempt_no=min(int(tries), 99) if isinstance(tries, int) and tries > 0 else 1,
        status=_text(d.get("status"), 40) or "open",  # only ?awb= sends it. The plain list is asked for open ones
        payment_mode=_text(d.get("payment_mode"), 40) or "COD",
        cod_amount=_amount(d.get("cod_amount")),
        item_name=_text(first.get("name"), 80),
        customer_name=_text(customer.get("name"), 120),
        phone=_text(customer.get("phone"), 40),
        preferred_language=language if isinstance(language, str) else None,
        address=_address(d.get("address")),
    )


def read_feed(d: dict) -> tuple[list[dict], int | None, int | None]:
    """The rows, unread, how many NDRs there are in all, and the next page. None for a number that makes no sense."""
    rows, total, after = d["data"], d.get("total"), d.get("next_page")
    if not isinstance(rows, list):
        raise ValueError("feed")
    if isinstance(total, str) and total.isascii() and total.isdigit():
        total = int(total)
    whole = lambda n: isinstance(n, int) and not isinstance(n, bool)
    if not whole(total) or not len(rows) <= total <= MOST_ROWS:
        total = None
    return rows, total, after if whole(after) and 1 < after <= last_page(MOST_ROWS) else None


def last_page(total: int) -> int:
    return max(1, -(-total // PER_PAGE))


def read_shipment(d: dict, read_at: datetime) -> Shipment:
    if not (isinstance(d["status"], str) and isinstance(d["payment_mode"], str)):
        raise ValueError("shipment")
    return Shipment(
        awb=_id(d["awb"]),
        status=d["status"],
        address=_address(d.get("address")),
        payment_mode=d["payment_mode"],
        opted_out=d["opted_out"] is True,
        cod_amount=_amount(d.get("cod_amount")),
        next_attempt=_slot(d.get("next_attempt")),
        payment_link=_link(d.get("payment_link")),
        timeline=[
            TimelineEntry(_time(e["at"]), str(e["event"]), str(e.get("detail") or "")) for e in d["timeline"]
        ],
        read_at=read_at,
    )


def read_pincode(d: dict, asked: str) -> PincodeResult:
    if str(d.get("pincode") or asked) != asked:
        raise ValueError("another pincode")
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
