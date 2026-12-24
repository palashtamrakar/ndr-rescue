"""POST /hooks/tms/{secret}: the TMS says there is a new NDR. It loses some of these calls and anyone could
invent one, so the body is not read. It only makes the poller look sooner."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Response
from starlette.concurrency import run_in_threadpool

from courier.poller import Poller


def router(ctx, poller: Poller, on_start: Callable[[], None]) -> APIRouter:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(on_start)  # runs after core has opened the database
        yield

    routes = APIRouter(lifespan=lifespan)

    @routes.post("/hooks/tms/{secret}")
    def hook(secret: str) -> Response:
        if not ctx.box.same(secret, ctx.settings.hook_secret):
            return Response(status_code=404)
        poller.wake()
        return Response(status_code=200)

    return routes
