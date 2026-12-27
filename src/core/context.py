"""Everything a part needs, passed to its `build(ctx)`. Look the other parts up on ctx when you use them,
not when you are built, so the order they are built in does not matter."""

import importlib
from dataclasses import dataclass, field

from core.brands import Brands
from core.clock import Clock
from core.db import Database
from core.secrets import Secrets
from core.settings import Settings
from core.types import Chat, Console, Courier, JobHandler, Reader

MODULES = {"reader": "nlu", "courier": "courier", "chat": "chat", "console": "console"}


@dataclass
class Context:
    settings: Settings
    db: Database
    clock: Clock
    box: Secrets
    brands: Brands = field(default_factory=Brands)
    reader: Reader = None  # type: ignore[assignment]
    courier: Courier = None  # type: ignore[assignment]
    chat: Chat = None  # type: ignore[assignment]
    console: Console = None  # type: ignore[assignment]

    def job_handlers(self) -> dict[str, JobHandler]:
        found: dict[str, JobHandler] = {}
        for part in (self.courier, self.chat, self.console):
            for kind, handler in part.job_handlers().items():
                if kind in found:
                    raise ValueError(f"two parts handle the job {kind}")
                found[kind] = handler
        return found


def build(settings: Settings, db: Database | None = None, clock: Clock | None = None) -> Context:
    ctx = Context(
        settings,
        db or Database(settings.database_url),
        clock or Clock(),
        Secrets(settings.app_secret, settings.id_secret),
    )
    for part, module in MODULES.items():
        name = f"fakes.{part}" if part in settings.fakes else module
        setattr(ctx, part, importlib.import_module(name).build(ctx))
    return ctx
