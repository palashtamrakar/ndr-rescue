"""The fake courier system itself: shipments, writes, keys, the rate limit and the faults."""

import json
import math
import random
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

import httpx

IST = timezone(timedelta(hours=5, minutes=30))
SLOTS = ("morning", "afternoon", "evening")
WRITES = {
    "reattempt": "reattempt",
    "address": "address",
    "payment-mode": "payment_mode",
    "rto": "rto",
    "opt-out": "opt_out",
}
FAULTS = {
    "lose_reply": "the call is done, the answer never comes",
    "lose_request": "the call never arrives, and no answer comes",
    "late": "no answer comes, and the call is done later, at deliver_late()",
    "error_before": "500, nothing done",
    "error_after": "500, but the call was done",
    "refuse": "a 4xx: status=422, code='BAD_DATE', nothing done",
    "limit": "429 with Retry-After (retry_after=5), nothing done",
    "slow": "the call is done and answered after seconds=10",
    "garbage": "the call is done, the answer is 200 but not JSON",
    "wrong_values": "200, but nothing is done and the old values come back",
}


@dataclass
class Answer:
    status: int
    body: dict | None = None
    headers: dict[str, str] = field(default_factory=dict)
    raw: bytes | None = None  # sent as it is, instead of body
    lost: bool = False  # close the connection, say nothing
    delay: float = 0

    def content(self) -> bytes:
        return self.raw if self.raw is not None else json.dumps(self.body, ensure_ascii=False).encode()


@dataclass
class Tenant:
    key: str
    tenant_id: str
    ndrs: list[dict] = field(default_factory=list)  # in feed order: new ones go last
    by_awb: dict[str, dict] = field(default_factory=dict)
    shipments: dict[str, dict] = field(default_factory=dict)
    replies: dict[str, dict] = field(default_factory=dict)  # Idempotency-Key -> the first result
    calls: deque = field(default_factory=deque)  # times counted by the rate limit


def error(status: int, code: str, message: str = "") -> Answer:
    return Answer(status, {"error": {"code": code, "message": message or code.replace("_", " ").lower()}})


class FakeTms:
    def __init__(
        self,
        now: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rate_limit: int = 30,
    ):
        self.now = now or (lambda: datetime.now(UTC))
        self.sleep = sleep
        self.rate_limit = rate_limit
        self.lock = threading.RLock()
        self.on_call: Callable[[], None] | None = None  # a test hook, run at each call before anything else
        self.reset()

    # ---- setting up
    def reset(self) -> None:
        with self.lock:
            self.tenants: dict[str, Tenant] = {}
            self.starting_ndrs: list[dict] = []  # what each new sandbox key gets a copy of
            self.faults: list[dict] = []
            self.random: dict = {}
            self.waiting: list[tuple] = []
            self.log: list[dict] = []  # every call: at, key, method, path, op, idem, status

    def tenant(self, key: str = "test-tms-key") -> Tenant:
        with self.lock:
            if key not in self.tenants:
                self.tenants[key] = Tenant(key, f"tn_{uuid4().hex[:8]}")
            return self.tenants[key]

    def load(self, rows: Iterable[dict], key: str = "test-tms-key") -> int:
        """Adds NDRs shaped like the feed (and like ndr_events.jsonl), at the end of the feed."""
        with self.lock:
            t, n = self.tenant(key), 0
            for source in rows:
                row = json.loads(json.dumps(source))
                row.pop("status", None)
                t.ndrs.append(row)
                t.by_awb[row["awb"]] = row
                row["_open"] = True
                t.shipments[row["awb"]] = {
                    "awb": row["awb"], "brand": row.get("brand"), "status": "NDR",
                    "payment_mode": row.get("payment_mode", "COD"), "cod_amount": row.get("cod_amount", 0),
                    "address": {k: v for k, v in row["address"].items() if k != "landmark"},
                    "next_attempt": None, "opted_out": False,
                    "timeline": [{"at": row["attempted_at"], "event": "DELIVERY_FAILED", "detail": row["reason_code"]}],
                }  # fmt: skip
                n += 1
            return n

    def add(self, awb: str, key: str = "test-tms-key", **fields) -> dict:
        """Adds one invented NDR. Any feed field can be given."""
        row = {
            "ndr_id": f"NDR{awb}", "awb": awb, "brand": "Plum", "reason_code": "CUSTOMER_NOT_REACHABLE",
            "courier_remark": "Invented for tests", "attempt_no": 1,
            "attempted_at": self._stamp(self.now() - timedelta(minutes=5)), "payment_mode": "COD", "cod_amount": 399,
            "customer": {"name": "Test Person", "phone": "0000000001", "preferred_language": None},
            "address": {"line1": "1 Old Lane", "city": "Pune", "pincode": "411001"},
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}], **fields,
        }  # fmt: skip
        self.load([row], key)
        return row

    def fail(self, kind: str, on: str = "write", times: int | None = 1, **detail) -> None:
        """Makes the next calls go wrong. `on` is any, read, write, feed, ndr, shipment, pincode or an op name.
        times=None means until heal()."""
        if kind not in FAULTS:
            raise ValueError(f"unknown fault {kind}")
        with self.lock:
            self.faults.append({"kind": kind, "on": on, "left": times, **detail})

    def fail_randomly(self, seed: int = 1, **chances: float) -> None:
        """For long runs, for example fail_randomly(error_before=0.04, error_after=0.03, lose_reply=0.05)."""
        if set(chances) - set(FAULTS):
            raise ValueError("unknown fault")
        self.random = {"rng": random.Random(seed), "chances": chances}

    def heal(self) -> None:
        with self.lock:
            self.faults, self.random = [], {}

    def deliver_late(self) -> int:
        """Now do the calls that were held back by `late`. Their answers go nowhere."""
        with self.lock:
            held, self.waiting = self.waiting, []
            for args in held:
                self._route(*args)
            return len(held)

    # ---- looking
    def shipment(self, awb: str, key: str = "test-tms-key") -> dict:
        with self.lock:
            return json.loads(json.dumps(self.tenant(key).shipments[awb]))

    def timeline(self, awb: str, key: str = "test-tms-key") -> list[dict]:
        return self.shipment(awb, key)["timeline"]

    def entries(self, awb: str, event: str, key: str = "test-tms-key") -> list[str]:
        return [e["detail"] for e in self.timeline(awb, key) if e["event"] == event]

    def bookings(self, awb: str, key: str = "test-tms-key") -> list[str]:
        """Every booked slot on this shipment. More than one is a double booking."""
        return self.entries(awb, "REATTEMPT_SCHEDULED", key)

    def calls(self, op: str | None = None) -> list[dict]:
        with self.lock:
            return [c for c in self.log if op in (None, c["op"], c["kind"])]

    def busiest_minute(self, key: str = "test-tms-key") -> int:
        """The most calls that arrived in any 60 seconds."""
        times, best, first = sorted(c["at"] for c in self.log if c["key"] == key), 0, 0
        for i, at in enumerate(times):
            while times[first] <= at - timedelta(seconds=60):
                first += 1
            best = max(best, i - first + 1)
        return best

    # ---- one call
    def handle(self, method: str, target: str, headers: dict, body: bytes = b"") -> Answer:
        """`headers` must have lower-case names."""
        if self.on_call:
            self.on_call()
        parts = urlsplit(target)
        path, query = unquote(parts.path), {k: v[-1] for k, v in parse_qs(parts.query).items()}
        try:
            data = json.loads(body) if body else {}
        except ValueError:
            return error(400, "BAD_REQUEST")
        if method == "POST" and path == "/v1/sandbox/tenants":
            t = self.tenant(f"fake_{uuid4().hex}")
            self.load(self.starting_ndrs, t.key)
            return Answer(201, {"tenant_id": t.tenant_id, "api_key": t.key, "ndr_events": len(t.ndrs)})
        key = headers.get("authorization", "").removeprefix("Bearer ")
        kind, op = self._kind(method, path, query)
        with self.lock:
            entry = {"at": self.now(), "key": key, "method": method, "path": path, "query": query, "kind": kind,
                     "op": op, "idem": headers.get("idempotency-key"), "body": data, "status": None}  # fmt: skip
            self.log.append(entry)
            if key not in self.tenants:
                entry["status"] = 401
                return error(401, "UNAUTHORIZED")
            t = self.tenants[key]
            answer = self._limited(t) or self._faulty(
                t, kind, op, (t, method, path, query, data, entry["idem"])
            )
            entry["status"] = None if answer.lost else answer.status
            return answer

    def _limited(self, t: Tenant) -> Answer | None:
        now = self.now()
        while t.calls and t.calls[0] <= now - timedelta(seconds=60):
            t.calls.popleft()
        if len(t.calls) >= self.rate_limit:
            wait = (t.calls[0] + timedelta(seconds=60) - now).total_seconds()
            return self._too_many(math.ceil(wait))
        t.calls.append(now)
        return None

    def _too_many(self, seconds: float) -> Answer:
        answer = error(429, "RATE_LIMITED")
        answer.headers["Retry-After"] = str(seconds)
        return answer

    def _kind(self, method: str, path: str, query: dict) -> tuple[str, str]:
        if method == "GET":
            if path.startswith("/v1/shipments/"):
                return "read", "shipment"
            if path.startswith("/v1/pincodes/"):
                return "read", "pincode"
            return "read", "ndr" if "awb" in query else "feed"
        return "write", WRITES.get(path.rsplit("/", 1)[-1], "other")

    def _faulty(self, t: Tenant, kind: str, op: str, args: tuple) -> Answer:
        fault = self._next_fault(kind, op)
        what = fault["kind"] if fault else None
        if what == "error_before":
            return error(500, "INTERNAL")
        if what == "refuse":
            return error(fault.get("status", 422), fault.get("code", "BAD_DATE"))
        if what == "limit":
            return self._too_many(fault.get("retry_after", 5))
        if what in ("lose_request", "late"):
            if what == "late":
                self.waiting.append(args)
            return Answer(0, lost=True)
        if what == "wrong_values" and kind == "write":
            shipment = t.shipments.get(self._awb(args[2]))
            return Answer(200, self._result(shipment)) if shipment else error(404, "NOT_FOUND")
        answer = self._route(*args)
        if what == "lose_reply":
            return Answer(0, lost=True)
        if what == "error_after":
            return error(500, "INTERNAL")
        if what == "garbage":
            return Answer(200, raw=b"<html>upstream error</html>")
        if what == "slow":
            answer.delay = fault.get("seconds", 10)
        return answer

    def _next_fault(self, kind: str, op: str) -> dict | None:
        for f in self.faults:
            if f["on"] in ("any", kind, op) and f["left"] != 0:
                if f["left"] is not None:
                    f["left"] -= 1
                return f
        if self.random:
            roll = self.random["rng"].random()
            for name, chance in self.random["chances"].items():
                if roll < chance:
                    return {"kind": name}
                roll -= chance
        return None

    # ---- what the real one does
    def _awb(self, path: str) -> str:
        found = re.match(r"/v1/shipments/([^/]+)", path)
        return found.group(1) if found else ""

    def _route(self, t: Tenant, method: str, path: str, query: dict, data: dict, idem: str | None) -> Answer:
        if method == "GET" and path == "/v1/ndr":
            return self._feed(t, query)
        if method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[-1]
            return Answer(200, {"pincode": pin, **self._pincode(pin)})
        if method == "POST" and path == "/v1/sandbox/ndr":  # the real body is not recorded: this one is ours
            row = self.add(data.get("awb") or f"DLVS{uuid4().hex[:8].upper()}", t.key, **data)
            return Answer(201, {k: v for k, v in row.items() if k != "_open"})
        if method == "POST" and path == "/v1/webhooks":  # accepted, and every event is "dropped"
            return Answer(201, {"url": data.get("url"), "event": "ndr.created"})
        shipment = t.shipments.get(self._awb(path))
        if shipment is None:
            return error(404, "NOT_FOUND")
        if method == "GET":
            return Answer(200, json.loads(json.dumps(shipment)))
        op = WRITES.get(path.rsplit("/", 1)[-1])
        if op is None:
            return error(404, "NOT_FOUND")
        if idem and idem in t.replies:  # the trap: even with another body, op or shipment
            return Answer(200, json.loads(json.dumps(t.replies[idem])))
        refused = self._write(t, shipment, op, data)
        if refused:
            return refused
        result = self._result(shipment)
        if idem:
            t.replies[idem] = result
        return Answer(200, json.loads(json.dumps(result)))

    def _feed(self, t: Tenant, query: dict) -> Answer:
        if "awb" in query:
            row = t.by_awb.get(query["awb"])
            data = [self._row(row, with_status=True)] if row else []
            return Answer(
                200, {"data": data, "page": 1, "per_page": 50, "total": len(data), "next_page": None}
            )
        page = max(1, int(query.get("page", 1)))
        size = min(50, max(1, int(query.get("per_page", 50))))
        wanted = query.get("status")
        rows = [r for r in t.ndrs if wanted is None or r["_open"] == (wanted == "open")]
        here = rows[(page - 1) * size : page * size]
        more = page + 1 if page * size < len(rows) else None
        body = {"data": [self._row(r) for r in here], "page": page, "per_page": size, "total": len(rows)}
        return Answer(200, {**body, "next_page": more})

    def _row(self, row: dict, with_status: bool = False) -> dict:
        out = {k: v for k, v in row.items() if k != "_open"}
        return {**out, "status": "open" if row["_open"] else "closed"} if with_status else out

    def _pincode(self, pin: str) -> dict:
        valid = bool(re.fullmatch(r"[1-9][0-9]{5}", pin))
        return {"valid": valid, "serviceable": valid and not pin.startswith("999")}

    def _write(self, t: Tenant, s: dict, op: str, data: dict) -> Answer | None:
        """Changes the shipment. Accepts a started slot, a booking after a return and an address with no
        landmark, because the real one does."""
        if op == "opt_out":
            s["opted_out"] = True
            return self._note(s, "CUSTOMER_OPTED_OUT", "")
        if s["opted_out"]:
            return error(409, "OPTED_OUT")
        if op == "reattempt":
            today = self.now().astimezone(IST).date()
            try:
                day = date.fromisoformat(str(data.get("date")))
            except ValueError:
                return error(422, "BAD_DATE")
            if not today <= day <= today + timedelta(days=3):
                return error(422, "BAD_DATE")
            if day.weekday() == 6:
                return error(422, "SUNDAY")
            if data.get("slot") not in SLOTS:
                return error(422, "BAD_SLOT")
            s["status"], s["next_attempt"] = (
                "REATTEMPT_SCHEDULED",
                {"date": data["date"], "slot": data["slot"]},
            )
            t.by_awb[s["awb"]]["_open"] = False
            return self._note(s, "REATTEMPT_SCHEDULED", f"{data['date']} {data['slot']}")
        if op == "address":
            served = self._pincode(str(data.get("pincode")))
            if not served["valid"]:
                return error(422, "BAD_PINCODE")
            if not served["serviceable"]:
                return error(422, "NOT_SERVICEABLE")
            new = {k: data[k] for k in ("line1", "landmark", "city", "pincode") if data.get(k)}
            s["address"] = {**s["address"], **new}
            return self._note(s, "ADDRESS_UPDATED", f"{s['address']['line1']}, {s['address']['pincode']}")
        if op == "payment_mode":
            if data.get("mode") != "prepaid":
                return error(422, "BAD_MODE")
            s["payment_mode"] = "PREPAID_PENDING"
            s["payment_link"] = f"https://pay.dellivery.example/{s['awb']}"
            return self._note(s, "PAYMENT_LINK_SENT", s["payment_link"])
        s["status"] = "RTO_CONFIRMED"
        t.by_awb[s["awb"]]["_open"] = False
        return self._note(s, "RTO_CONFIRMED", str(data.get("reason", "")))

    def _note(self, s: dict, event: str, detail: str) -> None:
        s["timeline"].append({"at": self._stamp(self.now()), "event": event, "detail": detail})

    def _result(self, s: dict) -> dict:
        keep = ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out")
        return {k: s.get(k) for k in keep}

    def _stamp(self, at: datetime) -> str:
        return at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    # ---- inside a test, with no network
    def transport(self) -> httpx.MockTransport:
        def answer(request: httpx.Request) -> httpx.Response:
            headers = {k.lower(): v for k, v in request.headers.items()}
            got = self.handle(request.method, request.url.raw_path.decode(), headers, request.read())
            patience = request.extensions.get("timeout", {}).get("read") or 5
            if got.lost or got.delay >= patience:
                self.sleep(patience)
                raise httpx.ReadTimeout("the fake TMS sent no answer", request=request)
            if got.delay:
                self.sleep(got.delay)
            return httpx.Response(got.status, headers=got.headers, content=got.content())

        return httpx.MockTransport(answer)
