"""Host check (blocks DNS rebinding), bearer-token auth and the last-resort error handler,
as pure ASGI middleware."""

import hmac
import logging
from collections.abc import Callable, Iterable

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketClose

from quantora_engine.core.errors import BadHost, EngineError, Unauthorized

log = logging.getLogger(__name__)

_POLICY_VIOLATION = 1008
WS_PROTOCOL = "quantora.v1"
WS_PATHS = frozenset({"/events"})
WS_UNAUTHORIZED = 4401
WS_FORBIDDEN_ORIGIN = 4403
_WS_TOKEN_PREFIX = b"token."


async def _reject(err: EngineError, scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "websocket":
        # Closing before accept makes the server answer the handshake with 403.
        await WebSocketClose(code=_POLICY_VIOLATION)(scope, receive, send)
    else:
        await JSONResponse(err.to_dict(), status_code=err.status)(scope, receive, send)


class HostCheckMiddleware:
    """Reject any request whose Host header isn't exactly `127.0.0.1:{port}`."""

    def __init__(self, app: ASGIApp, port_getter: Callable[[], int]) -> None:
        self.app = app
        self.port_getter = port_getter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            host = Headers(scope=scope).get("host")
            if host != f"127.0.0.1:{self.port_getter()}":
                log.warning("Rejected a request addressed to host %r.", host)
                err = BadHost(
                    "This request was not addressed to the Quantora engine.",
                    hint="Connect to 127.0.0.1 on the port the engine reported.",
                )
                await _reject(err, scope, receive, send)
                return
        await self.app(scope, receive, send)


def _offered_protocols(scope: Scope) -> list[bytes]:
    """Every `Sec-WebSocket-Protocol` entry, as raw bytes (the token may not be ASCII)."""
    raw = b",".join(v for k, v in scope["headers"] if k == b"sec-websocket-protocol")
    return [p.strip() for p in raw.split(b",") if p.strip()]


async def _refuse_ws(code: int, scope: Scope, receive: Receive, send: Send) -> None:
    """Accept, then close with `code`: a close before accept reaches a browser only as a
    failed handshake (1006), and the UI needs 4401/4403 to tell auth failures from drops.
    Nothing is sent before the close."""
    offered = WS_PROTOCOL.encode() in _offered_protocols(scope)
    ws = WebSocket(scope, receive, send)
    await ws.accept(subprotocol=WS_PROTOCOL if offered else None)
    await ws.close(code)


class TokenAuthMiddleware:
    """Require `Authorization: Bearer <token>` on every HTTP request.

    WebSockets (only `/events`; any other path closes with 1008) carry the token in
    `Sec-WebSocket-Protocol` as `quantora.v1, token.<token>`. A missing or wrong token
    closes with 4401, and an `Origin` outside `ws_origins` with 4403 (browsers do not apply
    CORS to WebSockets).
    """

    def __init__(self, app: ASGIApp, token: str, ws_origins: Iterable[str] = ()) -> None:
        self.app = app
        self._expected = f"Bearer {token}".encode()
        self._ws_token = token.encode()
        self._ws_origins = frozenset(ws_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            if scope["path"] not in WS_PATHS:
                err = Unauthorized("There is no WebSocket at this address.")
                await _reject(err, scope, receive, send)
                return
            code = self._ws_refusal(scope)
            if code is not None:
                await _refuse_ws(code, scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and not self._authorized(scope):
            err = Unauthorized(
                "This request is missing the engine's access token.",
                hint="Requests must come from the Quantora app.",
            )
            await _reject(err, scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _ws_refusal(self, scope: Scope) -> int | None:
        origin = Headers(scope=scope).get("origin")
        if origin is not None and origin not in self._ws_origins:
            log.warning("Refused a WebSocket from origin %r.", origin)
            return WS_FORBIDDEN_ORIGIN
        offered = _offered_protocols(scope)
        tokens = [
            p.removeprefix(_WS_TOKEN_PREFIX) for p in offered if p.startswith(_WS_TOKEN_PREFIX)
        ]
        # Raw bytes: compare_digest needs ASCII when given str, and headers may not be.
        valid = len(tokens) == 1 and hmac.compare_digest(tokens[0], self._ws_token)
        if not valid or WS_PROTOCOL.encode() not in offered:
            log.warning("Refused a WebSocket without a valid access token.")
            return WS_UNAUTHORIZED
        return None

    def _authorized(self, scope: Scope) -> bool:
        # Raw bytes: compare_digest needs ASCII when given str, and headers may not be.
        presented = next((v for k, v in scope["headers"] if k == b"authorization"), b"")
        return hmac.compare_digest(presented, self._expected)


INTERNAL_ERROR = EngineError(
    "engine.internal",
    "Something went wrong inside the Quantora engine.",
    hint="Try again. If it keeps happening, see the engine log for details.",
)


class InternalErrorMiddleware:
    """Turn an unexpected exception from a route into a 500 in the API's error shape.

    It sits inside CORS (Starlette's own handler for `Exception` runs outside every
    middleware, so its plain-text 500 has no CORS headers and the UI sees a network error).
    The exception is logged; the file log redacts secrets. If the response had already
    started, the exception is logged and re-raised: there is nothing left to replace.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracked(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked)
        except Exception:
            log.exception("Unexpected error in %s %s.", scope.get("method"), scope.get("path"))
            if started:
                raise
            response = JSONResponse(INTERNAL_ERROR.to_dict(), status_code=500)
            await response(scope, receive, send)
