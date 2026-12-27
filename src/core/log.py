"""Logging with personal data masked. Never pass message text to a logger, even in an error."""

import logging
import re
import sys

PATTERNS = [
    (re.compile(r"(?i)bearer\s+\S+"), "Bearer [hidden]"),
    (
        re.compile(r"(?i)((?:api_key|password|secret|token|authorization)[\"']?\s*[=:]\s*[\"']?)[^\s\"',}]+"),
        r"\1[hidden]",
    ),
    (re.compile(r"(/c/|/api/chat/|/hooks/tms/)[^/\s\"?]+"), r"\1[hidden]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
    # Phones, pincodes and shipment numbers, in any script. The short number of a chat stays
    (re.compile(r"(chat=[0-9a-f]{8}\b)|\d(?:[\s-]?\d){5,}"), lambda m: m[1] or "[digits]"),
]


def mask(text: str) -> str:
    for pattern, new in PATTERNS:
        text = pattern.sub(new, text)
    return text


class MaskingFormatter(logging.Formatter):
    """Masks the finished line, so arguments and stack traces are covered too."""

    def format(self, record: logging.LogRecord) -> str:
        return f"{self.formatTime(record)} {record.levelname} {record.name} {mask(self._body(record))}"

    def _body(self, record: logging.LogRecord) -> str:
        text = record.getMessage()
        if record.exc_info:
            kind = record.exc_info[0]
            text += (
                f" | {kind.__name__ if kind else 'error'}"  # the message of an error may quote the customer
            )
            tb = record.exc_info[2]
            while tb and tb.tb_next:
                tb = tb.tb_next
            if tb:
                text += f" at {tb.tb_frame.f_code.co_filename.rsplit('/', 1)[-1]}:{tb.tb_lineno}"
        return text


def setup(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(MaskingFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "httpcore", "uvicorn.access", "psycopg.pool"):  # they log web addresses
        logging.getLogger(noisy).setLevel(logging.WARNING)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
