"""Part 4, the ops console: live list, chat view, takeover, the STOP pop-up, the override report, timeline and
metrics. `build(ctx)` is the only thing the rest of the app uses."""

from fastapi import APIRouter

from console import purge, routes, takeover
from core.context import Context
from core.types import JobHandler


class OpsConsole:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self._router: APIRouter | None = None

    def router(self) -> APIRouter:
        if self._router is None:
            self._router = routes.router(self.ctx)
        return self._router

    def job_handlers(self) -> dict[str, JobHandler]:
        return {
            "purge": lambda job: purge.purge(self.ctx),
            "free_quiet": lambda job: takeover.free_quiet(self.ctx),
        }


def build(ctx: Context) -> OpsConsole:
    return OpsConsole(ctx)
