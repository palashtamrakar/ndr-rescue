"""The web service. Start it with: uvicorn core.app:create_app --factory --app-dir src"""

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from anyio import to_thread
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from core import context, log, settings
from core.jobs import Runner
from core.secrets import check_id_secret, ensure_tenant

web = logging.getLogger("web")
WEB_THREADS = 100
BODY_MAX = 64 * 1024  # bytes. The longest message we accept, in any script, is about half of this
WEB = Path(__file__).parent / "web"
SHARED = {"call.js": "text/javascript", "look.css": "text/css"}  # for the customer's page and the console


class BodyLimit:
    """Refuses a request with a body over BODY_MAX before reading all of it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = dict(scope["headers"]).get(b"content-length", b"0")
        if len(length) > 9 or length.isdigit() and int(length) > BODY_MAX:
            return await JSONResponse({"detail": "too large"}, 413)(scope, receive, send)
        size = 0

        async def counted() -> dict:  # a body sent in pieces does not say how long it will be
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > BODY_MAX:
                raise HTTPException(413, "too large")
            return message

        await self.app(scope, counted, send)


def create_app(ctx: context.Context | None = None) -> FastAPI:
    if ctx is None:
        log.setup()
        ctx = context.build(settings.load())
    runner = Runner(ctx.db, ctx.clock, ctx.job_handlers())

    def start() -> None:
        ctx.db.open()
        ctx.db.apply_schema()
        with ctx.db.tx() as conn:
            check_id_secret(conn, ctx.box, ctx.settings.tms_api_key, ctx.clock.now())
            ensure_tenant(conn, ctx.box, ctx.settings.tms_api_key, "live", poll=ctx.settings.poll_enabled)
        if ctx.settings.jobs_enabled:
            runner.start()

    def stop() -> None:
        runner.stop()
        ctx.db.close()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(start)
        # Many requests wait for the courier system. The test hooks may only use some of these (chat/eval_routes.py)
        to_thread.current_default_thread_limiter().total_tokens = WEB_THREADS
        yield
        await run_in_threadpool(stop)

    app = FastAPI(title="NDR rescue", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ctx = ctx
    app.add_middleware(BodyLimit)

    @app.middleware("http")
    async def record(request: Request, call_next):
        """Logs the route name, status and time. Never the address, the body or a token."""
        began = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            web.exception("unhandled error")
            response = JSONResponse({"detail": "internal error"}, status_code=500)
        route = getattr(request.scope.get("route"), "path", "no route")
        if route != "/healthz":
            ms = (time.perf_counter() - began) * 1000
            web.info("%s %s %d %.0f ms", request.method, route, response.status_code, ms)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
        return response

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        ok = await ctx.db.answers()
        body = {
            "ok": ok,
            "app_version": ctx.settings.app_version,
            "model_version": ctx.reader.model_version,
            "fingerprint": ctx.reader.fingerprint,
            "fakes": sorted(ctx.settings.fakes),
        }
        return JSONResponse(body, status_code=200 if ok else 503)

    def shared(name: str) -> None:
        def file() -> FileResponse:
            return FileResponse(WEB / name, media_type=SHARED[name], headers={"Cache-Control": "no-cache"})

        app.add_api_route(f"/{name}", file, methods=["GET"])

    for name in SHARED:
        shared(name)

    @app.get("/")
    def home() -> RedirectResponse:
        return RedirectResponse("/ops")

    for part in (ctx.courier, ctx.chat, ctx.console):
        app.include_router(part.router())
    return app
