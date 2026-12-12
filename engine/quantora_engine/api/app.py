"""The engine's HTTP app: security middleware, one error shape, and the route modules."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from quantora_engine import __version__
from quantora_engine.api import events
from quantora_engine.api.routes import (
    analysis,
    assistant,
    audit,
    bars,
    drawings,
    forecasts,
    instruments,
    jobs,
    live_candle,
    llm,
    logs,
    mcp,
    models,
    providers,
    research,
    settings,
    system,
    tasks,
    watchlists,
)
from quantora_engine.api.security import (
    HostCheckMiddleware,
    InternalErrorMiddleware,
    TokenAuthMiddleware,
)
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError

CORS_ORIGINS = ["tauri://localhost", "http://tauri.localhost", "http://localhost:1420"]


def _error(status: int, code: str, message: str, hint: str | None = None) -> JSONResponse:
    return JSONResponse({"code": code, "message": message, "hint": hint}, status_code=status)


async def _engine_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, EngineError)
    return JSONResponse(exc.to_dict(), status_code=exc.status)


async def _invalid_request(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    problems = []
    for err in exc.errors():
        loc = [str(p) for p in err.get("loc", ()) if p != "body"]
        problems.append(f"{'.'.join(loc)}: {err.get('msg', 'invalid')}" if loc else err["msg"])
    return _error(
        422,
        "request.invalid",
        "The request was not valid: " + "; ".join(problems),
        hint="Check the values you sent and try again.",
    )


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)
    response = _error(exc.status_code, f"http.{exc.status_code}", str(exc.detail))
    if exc.headers:
        response.headers.update(exc.headers)
    return response


def create_app(ctx: EngineContext, token: str, port_getter: Callable[[], int]) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await ctx.start()
        try:
            yield
        finally:
            try:
                await ctx.stop()  # monitor, then task queue, then event streams
            finally:
                ctx.close()

    # No Swagger/ReDoc pages: they load assets from a CDN. openapi.json stays for typegen.
    app = FastAPI(
        title="Quantora engine",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.ctx = ctx

    # Added last = outermost: Host check, then CORS (answers preflights and decorates
    # 401s and 500s so the UI can read them), then the last-resort error handler, then the
    # token check.
    app.add_middleware(TokenAuthMiddleware, token=token, ws_origins=CORS_ORIGINS)
    app.add_middleware(InternalErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=[
            *bars.EXPOSED_HEADERS,
            *analysis.EXTRA_EXPOSED_HEADERS,
        ],  # the UI reads the bar provenance from these
    )
    app.add_middleware(HostCheckMiddleware, port_getter=port_getter)

    app.add_exception_handler(EngineError, _engine_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(HTTPException, _http_error)

    app.include_router(system.router)
    app.include_router(settings.router)
    app.include_router(audit.router)
    app.include_router(logs.router)
    app.include_router(tasks.router)
    app.include_router(instruments.router)
    app.include_router(drawings.router)
    app.include_router(bars.router)
    app.include_router(analysis.router)
    app.include_router(jobs.router)
    app.include_router(models.router)
    app.include_router(forecasts.router)
    app.include_router(providers.router)
    app.include_router(llm.router)
    app.include_router(mcp.router)
    app.include_router(research.router)
    app.include_router(assistant.router)
    app.include_router(watchlists.router)
    app.include_router(events.router)
    app.include_router(live_candle.router)
    return app
