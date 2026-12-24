"""The fake courier system as a small web server.

Besides the real routes it has these, which need no key and do not count for the rate limit:

    GET    /_fake/shipments?key=K         every shipment of that key, with its timeline
    GET    /_fake/shipments/{awb}?key=K   one shipment, with its timeline
    POST   /_fake/ndrs      {"key": "K", "ndrs": [...]}                      adds NDRs, shaped like the feed
    POST   /_fake/faults    {"kind": "lose_reply", "on": "reattempt", "times": 1}
    POST   /_fake/random    {"seed": 1, "lose_reply": 0.05, "error_before": 0.04}
    DELETE /_fake/faults                                                     everything works again
    POST   /_fake/late                                                       does the calls held back by "late"
    POST   /_fake/clock     {"at": "2026-12-23T10:00:00+05:30"}              the clock runs on from there
    GET    /_fake/calls                                                      every call so far, with no key
    POST   /_fake/reset
"""

import json
import socketserver
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from tools.fake_tms.fake import FakeTms


class MovedClock:
    def __init__(self) -> None:
        self.moved = timedelta(0)

    def now(self) -> datetime:
        return datetime.now(UTC) + self.moved

    def set(self, at: str) -> None:
        self.moved = datetime.fromisoformat(at) - datetime.now(UTC)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def _any(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.path.startswith("/_fake/"):
            try:
                status, out = self._control(json.loads(body) if body else {})
            except (KeyError, ValueError, TypeError) as e:
                status, out = 400, {"error": f"{type(e).__name__}: {e}"}
            return self._send(status, json.dumps(out, default=str).encode(), {})
        headers = {k.lower(): v for k, v in self.headers.items()}
        got = self.server.tms.handle(self.command, self.path, headers, body)
        if got.lost:
            self.close_connection = True  # no status line at all: the caller sees a dropped connection
            return
        if got.delay:
            time.sleep(got.delay)
        self._send(got.status, got.content(), got.headers)

    do_GET = do_POST = do_DELETE = _any

    def _control(self, data: dict) -> tuple[int, object]:
        tms, parts = self.server.tms, urlsplit(self.path)
        key = parse_qs(parts.query).get("key", ["test-tms-key"])[-1]
        what = parts.path.removeprefix("/_fake/")
        match (self.command, what.split("/")):
            case ("GET", ["shipments"]):
                return 200, [tms.shipment(awb, key) for awb in list(tms.tenant(key).shipments)]
            case ("GET", ["shipments", awb]):
                return 200, tms.shipment(unquote(awb), key)
            case ("POST", ["ndrs"]):
                return 200, {"added": tms.load(data["ndrs"], data.get("key", "test-tms-key"))}
            case ("POST", ["faults"]):
                tms.fail(**data)
            case ("POST", ["random"]):
                tms.fail_randomly(**data)
            case ("DELETE", ["faults"]):
                tms.heal()
            case ("POST", ["late"]):
                return 200, {"done": tms.deliver_late()}
            case ("POST", ["clock"]):
                self.server.clock.set(data["at"])
            case ("GET", ["calls"]):
                return 200, [{k: v for k, v in c.items() if k != "key"} for c in tms.calls()]
            case ("POST", ["reset"]):
                tms.reset()
            case _:
                return 404, {"error": "no such route"}
        return 200, {"ok": True}

    def _send(self, status: int, content: bytes, headers: dict[str, str]) -> None:
        self.send_response(status)
        for name, value in {
            "Content-Type": "application/json",
            "Content-Length": str(len(content)),
            **headers,
        }.items():
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(content)
        except BrokenPipeError, ConnectionResetError:  # the caller stopped waiting
            self.close_connection = True

    def log_message(self, *args) -> None:  # addresses and pincodes are in the path: log nothing
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int = 8020, host: str = "127.0.0.1"):
        super().__init__((host, port), Handler)
        self.clock = MovedClock()
        self.tms = FakeTms(now=self.clock.now)

    def server_bind(self) -> None:
        """Without the name lookup that HTTPServer does here, which can take many seconds on a laptop."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
