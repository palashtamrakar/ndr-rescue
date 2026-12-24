"""The web service. Start it with: uvicorn core.app:create_app --factory --app-dir src"""

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from anyio import to_thread
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from core import context, log, settings
from core.jobs import Runner
from core.secrets import ensure_tenant

web = logging.getLogger("web")
WEB_THREADS = 100
WEB = Path(__file__).parent / "web"
SHARED = {"call.js": "text/javascript", "look.css": "text/css"}  # for the customer's page and the console


def create_app(ctx: context.Context | None = None) -> FastAPI:
    if ctx is None:
        log.setup()
        ctx = context.build(settings.load())
    runner = Runner(ctx.db, ctx.clock, ctx.job_handlers())

    def start() -> None:
        ctx.db.open()
        ctx.db.apply_schema()
        with ctx.db.tx() as conn:
            ensure_tenant(conn, ctx.box, ctx.settings.tms_api_key, "live", poll=ctx.settings.poll_enabled)
        if ctx.settings.jobs_enabled:
            runner.start()

    def stop() -> None:
        runner.stop()
        ctx.db.close()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(start)
        # A test hook may wait a minute for a free courier call. The console and /healthz must not wait with it
        to_thread.current_default_thread_limiter().total_tokens = WEB_THREADS
        yield
        await run_in_threadpool(stop)

    app = FastAPI(title="NDR rescue", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.ctx = ctx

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
    def healthz() -> JSONResponse:
        try:
            with ctx.db.tx() as conn:
                conn.execute("SELECT 1")
            ok = True
        except Exception:
            ok = False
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
