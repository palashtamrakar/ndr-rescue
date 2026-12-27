"""Settings from the environment, or from .env on a laptop. Never print this object's secrets."""

import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
PARTS = ("reader", "courier", "chat", "console")


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str = field(repr=False)
    app_secret: str = field(repr=False)
    ops_password: str = field(repr=False)
    manager_password: str = field(
        repr=False
    )  # opens the override report, which operators cannot mark as seen
    hook_secret: str = field(repr=False)
    tms_base_url: str
    tms_api_key: str = field(repr=False)
    id_secret: str | None = field(default=None, repr=False)  # makes the hashes that remember a STOP
    eval_enabled: bool = False
    reviewer_login: bool = False  # anybody may enter the desk without a password. Only for a demo
    poll_enabled: bool = False
    jobs_enabled: bool = True
    fakes: frozenset[str] = frozenset()
    turn_deadline_s: float = 25
    hook_deadline_s: float = 65  # a tester may use up one key's calls, and the next is free after up to 61 s
    reminder_min: float = 45
    handoff_min: float = 45
    desk_overdue_min: float = 60  # assumed. A desk case that waits longer is marked, and comes first
    operator_quiet_min: float = 15  # a customer waits and their operator does nothing: the chat is free again
    desk_hours: tuple[time, time] = (time(8), time(21))  # assumed. Every day, India time. Customers are told
    admin_email: str = ""  # the desk's first admin, who may block and allow addresses. Empty: nobody can
    return_person_from: int = 10_000  # assumed. Rupees. A return from here on needs a person. 0 switches it off
    stop_popup_s: float = 10
    slot_starts: dict[str, time] = field(
        default_factory=lambda: {"morning": time(9), "afternoon": time(13), "evening": time(17)}
    )
    quiet_hours: tuple[time, time] | None = (time(21), time(8))  # no first message and no reminder, India time
    opt_out_scope: str = "person"  # person | shipment. Test-hook chats always use shipment
    reader_mode: str = "normal"  # normal | ask_only
    ai_fallback: str = "off"  # off | recorded | live
    calls_enabled: bool = True
    ice_servers: tuple[dict, ...] = field(default=(), repr=False)  # may hold a relay password
    keep_days: int = 365
    cost_chat_inr: float = 0.82  # assumed, see docs/system-design.md section 13
    cost_handoff_inr: float = 12
    app_version: str = "dev"


REQUIRED = (
    "DATABASE_URL",
    "APP_SECRET",
    "OPS_PASSWORD",
    "MANAGER_PASSWORD",
    "HOOK_SECRET",
    "TMS_BASE_URL",
    "TMS_API_KEY",
)


def read_env_file(path: Path) -> dict[str, str]:
    """A value with ` #`, quotes or spaces at an end must stand in quotes. A `$` means nothing special."""
    return {k: v for k, v in dotenv_values(path, interpolate=False).items() if v is not None}


def _ice_servers(text: str) -> tuple[dict, ...]:
    """What browsers need to find each other across networks, in the shape they expect it."""
    try:
        servers = json.loads(text)
        good = isinstance(servers, list) and all(
            isinstance(s.get("urls"), str | list) and set(s) <= {"urls", "username", "credential"}
            for s in servers
        )
    except ValueError, AttributeError:
        good = False
    if not good:
        raise SystemExit(
            'ICE_SERVERS must look like [{"urls": "stun:stun.example.com"}]. See docs/runbook.md'
        )
    return tuple(servers)


ON, OFF = ("1", "true", "yes", "on"), ("0", "false", "no", "off")
NUMBERS = {  # smallest and largest value that makes sense
    "turn_deadline_s": (1, 300),
    "hook_deadline_s": (1, 600),
    "reminder_min": (1, 7 * 24 * 60),
    "handoff_min": (1, 7 * 24 * 60),
    "desk_overdue_min": (1, 7 * 24 * 60),
    "operator_quiet_min": (1, 7 * 24 * 60),
    "return_person_from": (0, 10_000_000),
    "stop_popup_s": (1, 300),
    "cost_chat_inr": (0, 100_000),
    "cost_handoff_inr": (0, 100_000),
    "keep_days": (0, 36_500),
}
SHORTEST = {"APP_SECRET": 32, "HOOK_SECRET": 12, "OPS_PASSWORD": 8, "MANAGER_PASSWORD": 8}


def _number(name: str, text: str, whole: bool = False) -> float:
    low, high = NUMBERS[name]
    try:
        value = int(text) if whole else float(text)
    except ValueError:
        value = math.nan
    if not low <= value <= high:  # also false for "nan"
        raise SystemExit(f"{name.upper()} must be a number from {low} to {high}")
    return value


def _times(name: str, text: str, split: str, how: str, good: Callable[[list[time]], bool]) -> list[time]:
    try:
        found = [time.fromisoformat(x.strip()) for x in text.split(split)]
    except ValueError:
        found = []
    if not good(found):
        raise SystemExit(f"{name} must look like {how}")
    return found


def _check(env: dict[str, str]) -> None:
    """Values that would start, and then be unsafe or never work."""
    for name, least in SHORTEST.items():
        if len(env[name]) < least:
            raise SystemExit(f"{name} is too short. Use at least {least} characters")
    if env["OPS_PASSWORD"] == env["MANAGER_PASSWORD"]:
        raise SystemExit("OPS_PASSWORD and MANAGER_PASSWORD must differ, or nobody is a manager")
    if not env["DATABASE_URL"].startswith(("postgres://", "postgresql://")):
        raise SystemExit("DATABASE_URL must start with postgresql://")
    address = urlsplit(env["TMS_BASE_URL"])
    if address.scheme not in ("http", "https") or not address.hostname:
        raise SystemExit("TMS_BASE_URL must be a web address that starts with https://")


def load(env: dict[str, str] | None = None) -> Settings:
    env = {**read_env_file(ROOT / ".env"), **os.environ} if env is None else env
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise SystemExit(f"Missing settings: {', '.join(missing)}. See .env.example")
    _check(env)
    kw: dict = {k.lower(): env[k] for k in REQUIRED}
    kw["database_url"] = kw["database_url"].replace("postgres://", "postgresql://", 1)
    for name in ("eval_enabled", "reviewer_login", "poll_enabled", "jobs_enabled", "calls_enabled"):
        if text := env.get(name.upper(), "").strip().lower():
            if text not in ON + OFF:
                raise SystemExit(f"{name.upper()} must be true or false")
            kw[name] = text in ON
    for name in NUMBERS:
        if env.get(name.upper()):
            kw[name] = _number(name, env[name.upper()], whole=name in ("keep_days", "return_person_from"))
    kw["admin_email"] = env.get("ADMIN_EMAIL", "").strip().lower()
    kw["id_secret"] = env.get("ID_SECRET") or None
    if env.get("ICE_SERVERS"):
        kw["ice_servers"] = _ice_servers(env["ICE_SERVERS"])
    if env.get("SLOT_STARTS"):
        how = "09:00,13:00,17:00: three times, the earliest first"
        good = lambda t: len(t) == 3 and t[0] < t[1] < t[2]
        hours = _times("SLOT_STARTS", env["SLOT_STARTS"], ",", how, good)
        kw["slot_starts"] = dict(zip(("morning", "afternoon", "evening"), hours, strict=True))
    if env.get("DESK_HOURS"):
        good = lambda t: len(t) == 2 and t[0] < t[1]
        how = "08:00-21:00, the earlier time first"
        kw["desk_hours"] = tuple(_times("DESK_HOURS", env["DESK_HOURS"], "-", how, good))
    if quiet := env.get("QUIET_HOURS", "").strip().lower():
        good = lambda t: len(t) == 2 and t[0] != t[1]
        how = "21:00-08:00, or off"
        kw["quiet_hours"] = None if quiet in OFF else tuple(_times("QUIET_HOURS", quiet, "-", how, good))
    choices = {
        "opt_out_scope": ("person", "shipment"),
        "reader_mode": ("normal", "ask_only"),
        "ai_fallback": ("off", "recorded", "live"),
    }
    for name, allowed in choices.items():
        if env.get(name.upper()):
            if env[name.upper()] not in allowed:
                raise SystemExit(f"{name.upper()} must be one of {', '.join(allowed)}")
            kw[name] = env[name.upper()]
    fakes = frozenset(x.strip() for x in env.get("FAKES", "").split(",") if x.strip())
    if fakes - set(PARTS):
        raise SystemExit(f"FAKES may only name {', '.join(PARTS)}")
    if fakes and env.get("RENDER"):  # Render sets this itself. A fake courier says "Booked" and books nothing
        raise SystemExit("FAKES must be empty on a server")
    version = env.get("RENDER_GIT_COMMIT") or env.get("APP_VERSION") or "dev"
    return Settings(**kw, fakes=fakes, app_version=version[:12])
