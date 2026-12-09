"""Engine entry point: `python -m quantora_engine`, spawned by the Tauri shell.

stdin carries JSON control lines (see core/control.py); stdout carries exactly one line,
`READY port=N`, once the HTTP server is accepting connections. Everything else goes to the
log files, or to stderr if the engine can't start.
"""

import asyncio
import concurrent.futures
import io
import json
import logging
import os
import socket
import sys
import threading
from collections.abc import Callable
from typing import NoReturn

import uvicorn

from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.control import ControlChannel
from quantora_engine.core.errors import EngineError
from quantora_engine.core.logging import configure_logging
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore

log = logging.getLogger("quantora_engine")

# The shell sends SIGTERM 5 s after asking the engine to stop (SIGKILL at 7 s). Budget, worst
# case (a task that ignores its cancel token, DuckDB queries running in worker threads):
# HTTP drain 1 s + task stop 1.5 s + cancel grace 0.5 s (context.QUEUE_*) = 3.0 s; the
# stop-time cache recency flush (0.1 s) is skipped when a task overran its stop timeout.
# Then close(): recency flush, at most 0.1 s waiting for the cache lane (CACHE_FLUSH_TIMEOUT_S)
# + waiting for the writer lane to checkpoint 0.25 s (skipped if a write still runs) + DuckDB
# close 0.5 s (context.DB_*; running queries are interrupted) = 3.0 + 0.85 = 3.85 s, plus the
# checkpoint itself. With every task stopping in time, the worst case is smaller (a stop-time
# flush of 0.1 s replaces the 0.5 s cancel grace).
# Worker threads still busy after that (e.g. pure-Python work) are not waited for: the
# process exits once the databases are closed.
GRACEFUL_SHUTDOWN_S = 1


class _NoWaitExecutor(concurrent.futures.ThreadPoolExecutor):
    """The loop's default executor (`asyncio.to_thread`). `asyncio.run` joins it on exit for
    up to 300 s; never wait for its threads, they're abandoned at exit."""

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        super().shutdown(wait=False, cancel_futures=True)


async def _serve(server: "_Server", sock: socket.socket) -> None:
    asyncio.get_running_loop().set_default_executor(_NoWaitExecutor())
    await server.serve(sockets=[sock])


def _exit_now(code: int) -> NoReturn:
    """Exit without joining worker threads (a stuck one would hold the process past the
    shell's SIGKILL); everything the engine owns is already closed and logged."""
    logging.shutdown()
    sys.stderr.flush()
    os._exit(code)


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, on_started: Callable[[], None]) -> None:
        super().__init__(config)
        self._on_started = on_started

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started:
            self._on_started()


def _fail(err: EngineError) -> NoReturn:
    print(json.dumps(err.to_dict()), file=sys.stderr, flush=True)
    raise SystemExit(1)


def main() -> None:
    ready_out = sys.stdout
    # Anything else that prints (a library, a stray debug line) lands on stderr instead.
    sys.stdout = sys.stderr
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")

    secrets = SecretStore()
    server: _Server | None = None
    ctx: EngineContext | None = None

    def on_secret(name: str, value: str | None) -> None:  # runs on the control-channel thread
        if value is None:
            secrets.remove(name)
        else:
            secrets.set(name, value)
        log.info("Secret %s %s.", name, "removed" if value is None else "updated")
        if ctx is not None:
            ctx.record_secret_change(name, removed=value is None)  # the name, never the value

    out_lock = threading.Lock()

    def emit_secret(change: dict[str, object]) -> None:
        """Hand a changed ChatGPT token to the shell (private stdout line, never logged)."""
        with out_lock:
            ready_out.write("SECRET " + json.dumps(change, separators=(",", ":")) + "\n")
            ready_out.flush()

    def on_shutdown() -> None:  # runs on the control-channel thread
        if server is not None:
            server.should_exit = True
        if ctx is not None:
            ctx.request_stop()  # tasks start stopping while the HTTP server drains

    channel = ControlChannel(stdin, on_secret, on_shutdown)
    try:
        init = channel.read_init()
    except EngineError as err:
        _fail(err)
    for name, value in init.secrets.items():
        try:
            secrets.set(name, value)
        except ValueError as exc:
            _fail(EngineError("control.bad_init", f"The init message had a bad secret: {exc}"))
    token = init.token

    paths = DataPaths.from_env()
    paths.ensure()
    configure_logging(paths, secrets=lambda: [token, *secrets.values()])

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port: int = sock.getsockname()[1]

    try:
        ctx = EngineContext.create(paths, secrets)
        ctx.auto_symbol_lists = True  # fetch empty provider symbol lists when online
        ctx.secret_sink = emit_secret
    except EngineError as err:
        log.exception("Engine could not start: %s", err.code)
        sock.close()
        _fail(err)
    except Exception:
        log.exception("Engine could not start.")
        sock.close()
        _fail(
            EngineError(
                "engine.startup_failed",
                "The engine could not start.",
                hint="See the engine log for details.",
            )
        )

    def announce_ready() -> None:
        log.info("Engine listening on 127.0.0.1:%d.", port)
        with out_lock:
            ready_out.write(f"READY port={port}\n")
            ready_out.flush()

    app = create_app(ctx, token, lambda: port)
    config = uvicorn.Config(
        app,
        log_config=None,
        access_log=False,
        lifespan="on",
        # Named, not "auto": without the `websockets` package, "auto" only logs a warning and
        # answers every upgrade as plain HTTP (the UI then sees a 401 on /events forever).
        ws="websockets-sansio",
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S,
    )
    server = _Server(config, on_started=announce_ready)
    channel.start()
    try:
        asyncio.run(_serve(server, sock))
    except SystemExit:
        if server.started:
            raise
        # uvicorn exits (code 3) when the lifespan startup fails; reported below instead.
    finally:
        sock.close()
        ctx.close()  # no-op when the lifespan already closed it
    if not server.started:  # the lifespan startup failed; uvicorn logged why
        log.error("Engine could not start: its startup did not complete.")
        _fail(
            EngineError(
                "engine.startup_failed",
                "The engine could not start.",
                hint="See the engine log for details.",
            )
        )
    log.info("Engine stopped.")
    _exit_now(0)


if __name__ == "__main__":
    main()
