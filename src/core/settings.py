"""Settings from the environment, or from .env on a laptop. Never print this object's secrets."""

import json
import os
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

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
    poll_enabled: bool = False
    jobs_enabled: bool = True
    fakes: frozenset[str] = frozenset()
    turn_deadline_s: float = 25
    hook_deadline_s: float = 65  # a tester may use up one key's calls, and the next is free after up to 61 s
    reminder_min: float = 45
    handoff_min: float = 45
    desk_overdue_min: float = 60  # assumed. A desk case that waits longer is marked, and comes first
    stop_popup_s: float = 10
    slot_starts: dict[str, time] = field(
        default_factory=lambda: {"morning": time(9), "afternoon": time(13), "evening": time(17)}
    )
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


def load(env: dict[str, str] | None = None) -> Settings:
    env = {**read_env_file(ROOT / ".env"), **os.environ} if env is None else env
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise SystemExit(f"Missing settings: {', '.join(missing)}. See .env.example")
    kw: dict = {k.lower(): env[k] for k in REQUIRED}
    kw["database_url"] = kw["database_url"].replace("postgres://", "postgresql://", 1)
    for name in ("eval_enabled", "poll_enabled", "jobs_enabled", "calls_enabled"):
        if env.get(name.upper()):
            kw[name] = env[name.upper()].lower() in ("1", "true", "yes", "on")
    minutes = ("turn_deadline_s", "hook_deadline_s", "reminder_min", "handoff_min", "desk_overdue_min", "stop_popup_s")
    for name in minutes:
        if env.get(name.upper()):
            kw[name] = float(env[name.upper()])
    for name in ("cost_chat_inr", "cost_handoff_inr"):
        if env.get(name.upper()):
            kw[name] = float(env[name.upper()])
    kw["id_secret"] = env.get("ID_SECRET") or None
    if env.get("KEEP_DAYS"):
        kw["keep_days"] = int(env["KEEP_DAYS"])
    if env.get("ICE_SERVERS"):
        kw["ice_servers"] = _ice_servers(env["ICE_SERVERS"])
    if env.get("SLOT_STARTS"):  # 09:00,13:00,17:00
        hours = [time.fromisoformat(x.strip()) for x in env["SLOT_STARTS"].split(",")]
        kw["slot_starts"] = dict(zip(("morning", "afternoon", "evening"), hours, strict=True))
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
    version = env.get("RENDER_GIT_COMMIT") or env.get("APP_VERSION") or "dev"
    return Settings(**kw, fakes=fakes, app_version=version[:12])
