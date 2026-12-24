"""A fake console: one page that says it is fake."""

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse


class FakeConsole:
    def router(self) -> APIRouter:
        r = APIRouter()
        r.add_api_route(
            "/ops", lambda: PlainTextResponse("The ops console is not built yet."), methods=["GET"]
        )
        return r

    def job_handlers(self) -> dict:
        return {}


def build(ctx) -> FakeConsole:
    return FakeConsole()
