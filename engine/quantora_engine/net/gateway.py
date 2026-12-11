"""EgressGateway: the only path from the engine to the internet.

Every request is checked against the network mode and the host allowlist before anything is
sent, and every attempt is audited (never with query values or headers). Failures that are
worth retrying are retried with backoff.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NoReturn

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus, WebSocketException

from quantora_engine.core.errors import EngineError, ProviderError
from quantora_engine.store.sqlite import AppDB

if TYPE_CHECKING:
    import httpx2

log = logging.getLogger(__name__)

PROVIDER_HOSTS: frozenset[str] = frozenset(
    {
        "data.alpaca.markets",
        "paper-api.alpaca.markets",
        "api.alpaca.markets",
        "data-api.binance.vision",
        "api.binance.com",
    }
)
# CDN host is the one spike 1 observed. A later host fails closed.
MODEL_HOSTS: frozenset[str] = frozenset({"huggingface.co", "us.aws.cdn.hf.co"})
# Language-model hosts. Reachable only in Hybrid mode, through `request_llm`.
# api.openai.com serves the API-key backend; the other two serve ChatGPT sign-in (the OAuth
# server and the Codex inference endpoint). The LLM client uses them only for that backend.
LLM_HOSTS: frozenset[str] = frozenset({"api.openai.com", "auth.openai.com", "chatgpt.com"})
EGRESS_ALLOWLIST: frozenset[str] = PROVIDER_HOSTS | MODEL_HOSTS | LLM_HOSTS
AlpacaStreamFeed = Literal["iex", "delayed_sip"]
_ALPACA_STREAM_HOST = "stream.data.alpaca.markets"
_ALPACA_STREAM_PATHS = {"iex": "/v2/iex", "delayed_sip": "/v2/delayed_sip"}
_WS_LOG = logging.Logger("quantora.egress.websocket", level=logging.CRITICAL + 1)

MAX_ATTEMPTS = 5
MAX_BACKOFF_S = 30.0
MAX_RETRY_AFTER_S = 60.0
CLOSE_TIMEOUT_S = 0.5


class NetworkMode(StrEnum):
    OFFLINE = "offline"
    SYNC = "sync"
    HYBRID = "hybrid"  # sync plus the language-model hosts (Phase 4)


class EgressRefused(EngineError):
    """A request was refused before anything was sent."""

    status = 409


class BlockedByNetworkMode(EgressRefused):
    def __init__(self, message: str | None = None, hint: str | None = None) -> None:
        super().__init__(
            "network.blocked",
            message or "Quantora is offline, so nothing was sent.",
            hint or "Switch the network mode to Sync in Settings to fetch data.",
        )


class LlmNeedsHybrid(EgressRefused):
    def __init__(self) -> None:
        super().__init__(
            "network.llm_needs_hybrid",
            "AI requests are only sent in Hybrid mode, so nothing was sent.",
            "Switch to Hybrid in Settings.",
        )


class HostNotAllowed(EgressRefused):
    def __init__(self, host: str) -> None:
        super().__init__(
            "network.host_not_allowed",
            f"Quantora only talks to its data providers, and {host or 'that address'} is not "
            "one of them.",
            "This is a safety limit built into the app. Nothing was sent.",
        )


def _retry_after(headers: Mapping[str, str]) -> float | None:
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None  # an HTTP date: fall back to the normal backoff


def _backoff(attempt: int) -> float:
    """Delay before the next attempt; `attempt` counts from 0."""
    return min(MAX_BACKOFF_S, 0.5 * 2.0**attempt) + random.uniform(0.0, 0.25)


class _Flight:
    """One request in progress, so a switch to offline can abort it."""

    def __init__(self) -> None:
        self.task: asyncio.Task[Any] | None = None
        self.aborted = False


class _DirectSocket(connect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        # Credentials are only for the exact configured endpoint.
        return exc


class EgressGateway:
    def __init__(
        self,
        app_db: AppDB,
        mode_getter: Callable[[], NetworkMode],
        allowlist: frozenset[str] = PROVIDER_HOSTS,
        *,
        model_hosts: frozenset[str] = MODEL_HOSTS,
        llm_hosts: frozenset[str] = LLM_HOSTS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._db = app_db
        self._mode = mode_getter
        self._allowlist = allowlist
        self._model_hosts = model_hosts
        self._llm_hosts = llm_hosts
        self._sleep = sleep
        self._client: httpx.AsyncClient | None = None
        self._flights: set[_Flight] = set()
        self._mcp_tasks: set[asyncio.Task[Any]] = set()
        self._closing: set[asyncio.Task[None]] = set()

    # -- public ------------------------------------------------------------

    @asynccontextmanager
    async def alpaca_stock_stream(
        self, feed: AlpacaStreamFeed, headers: Mapping[str, str]
    ) -> AsyncIterator[ClientConnection]:
        """Open an allowlisted Alpaca stock socket and track it for its full lifetime."""
        host, path = _ALPACA_STREAM_HOST, _ALPACA_STREAM_PATHS[feed]
        method = "WS"
        if self._mode() is NetworkMode.OFFLINE:
            self._refuse(method, host, path, "alpaca", BlockedByNetworkMode())
        flight = _Flight()
        flight.task = asyncio.current_task()
        self._flights.add(flight)
        started = time.monotonic()
        opened = False
        try:
            async with _DirectSocket(
                f"wss://{host}{path}",
                additional_headers=headers,
                proxy=None,
                logger=_WS_LOG,
                open_timeout=5,
                close_timeout=CLOSE_TIMEOUT_S,
                ping_interval=10,
                ping_timeout=5,
                max_size=256 * 1024,
                max_queue=64,
            ) as socket:
                opened = True
                self._audit(
                    method,
                    host,
                    path,
                    "alpaca",
                    round((time.monotonic() - started) * 1000),
                    status=101,
                )
                yield socket
        except asyncio.CancelledError:
            if not opened:
                self._audit(
                    method,
                    host,
                    path,
                    "alpaca",
                    round((time.monotonic() - started) * 1000),
                    status=None,
                    error="cancelled",
                )
            if flight.aborted:
                raise BlockedByNetworkMode() from None
            raise
        except (OSError, TimeoutError, WebSocketException) as exc:
            status = exc.response.status_code if isinstance(exc, InvalidStatus) else None
            if not opened:
                self._audit(
                    method,
                    host,
                    path,
                    "alpaca",
                    round((time.monotonic() - started) * 1000),
                    status=status,
                    error=type(exc).__name__,
                )
            rejected = status in (401, 403)
            raise ProviderError(
                "provider.invalid_credentials" if rejected else "provider.network_error",
                "Alpaca refused the data feed." if rejected else "The Alpaca connection dropped.",
                (
                    "Check your Alpaca connection in Data → Providers."
                    if rejected
                    else "Try again later."
                ),
            ) from None
        finally:
            self._flights.discard(flight)

    async def request(
        self,
        method: str,
        url: str,
        *,
        provider: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> httpx.Response:
        try:
            parsed = httpx.URL(url)
        except httpx.InvalidURL:
            self._refuse(method, "", "", provider, HostNotAllowed(""))
        host, path = parsed.host.lower(), parsed.path or "/"
        self._check(method, host, path, parsed, provider)
        flight = _Flight()
        flight.task = asyncio.ensure_future(
            self._send(method, url, host, path, provider, params, headers, timeout)
        )
        self._flights.add(flight)
        try:
            response: httpx.Response = await flight.task
            return response
        except asyncio.CancelledError:
            if flight.aborted:
                raise BlockedByNetworkMode(
                    "Quantora went offline, so the request was stopped.",
                    "Switch the network mode back to Sync to continue.",
                ) from None
            raise
        finally:
            self._flights.discard(flight)

    async def request_llm(
        self,
        method: str,
        url: str,
        *,
        provider: str,
        content: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 120.0,
    ) -> httpx.Response:
        """A language-model request: Hybrid mode only, LLM hosts only. The body is never audited."""
        try:
            parsed = httpx.URL(url)
        except httpx.InvalidURL:
            self._refuse(method, "", "", provider, HostNotAllowed(""))
        host, path = (parsed.host or "").lower(), parsed.path or "/"
        self._check_llm(method, host, path, parsed, provider)
        flight = _Flight()
        flight.task = asyncio.ensure_future(
            self._send(
                method, url, host, path, provider, None, headers, timeout, content=content, llm=True
            )
        )
        self._flights.add(flight)
        try:
            response: httpx.Response = await flight.task
            return response
        except asyncio.CancelledError:
            if flight.aborted:
                raise BlockedByNetworkMode(
                    "Quantora went offline, so the request was stopped.",
                    "Switch the network mode back to Hybrid to continue.",
                ) from None
            raise
        finally:
            self._flights.discard(flight)

    async def download(
        self,
        url: str,
        dest: Path,
        *,
        expected_sha256: str,
        expected_bytes: int,
        provider: str,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        """Stream a model file. Redirects are checked one hop at a time against model hosts."""
        from quantora_engine.net.download import stream_download

        flight = _Flight()
        flight.task = asyncio.ensure_future(
            stream_download(
                self,
                url,
                dest,
                expected_sha256=expected_sha256,
                expected_bytes=expected_bytes,
                provider=provider,
                on_progress=on_progress,
            )
        )
        self._flights.add(flight)
        try:
            await flight.task
        except asyncio.CancelledError:
            if flight.aborted:
                raise BlockedByNetworkMode(
                    "Quantora went offline, so the download was stopped.",
                    "Switch the network mode back to Sync to continue.",
                ) from None
            raise
        finally:
            self._flights.discard(flight)

    async def sleep(self, seconds: float) -> None:
        """Wait like the gateway does when retrying: cancel_all (going offline) aborts it."""
        flight = _Flight()
        flight.task = asyncio.ensure_future(self._sleep(seconds))
        self._flights.add(flight)
        try:
            await flight.task
        except asyncio.CancelledError:
            if flight.aborted:
                raise BlockedByNetworkMode(
                    "Quantora went offline, so the wait was stopped.",
                    "Switch the network mode back to Sync to continue.",
                ) from None
            raise
        finally:
            self._flights.discard(flight)

    @asynccontextmanager
    async def mcp_client(
        self, endpoint: str, token: str | None, permitted: Callable[[], bool]
    ) -> AsyncIterator[httpx2.AsyncClient]:
        """Build the SDK HTTP client with the checked transport as its only egress."""
        import httpx2

        from quantora_engine.net.mcp import (
            McpDestinationError,
            McpTransport,
            normalize_endpoint,
            public_ip,
        )

        endpoint = normalize_endpoint(endpoint)
        host = httpx2.URL(endpoint).host
        path = "/(configured MCP endpoint)"

        def guard() -> None:
            refusal = self._llm_mode_refusal()
            if refusal is not None:
                self._refuse("MCP", host, path, "mcp", refusal)
            if not permitted():
                self._db.audit("egress_blocked", "refused", host, {"provider": "mcp"})
                raise McpDestinationError()

        def audit(method: str, elapsed: int, status: int | None, error: str | None) -> None:
            self._audit(method, host, path, "mcp", elapsed, status=status, error=error)

        guard()
        task = asyncio.current_task()
        assert task is not None
        self._mcp_tasks.add(task)
        try:
            try:
                peer = await public_ip(host)
            except McpDestinationError as exc:
                audit("DNS", 0, None, exc.code)
                raise
            guard()
            async with httpx2.AsyncClient(
                transport=McpTransport(endpoint, peer, guard, audit, token),
                follow_redirects=False,
                trust_env=False,
                timeout=5.0,
            ) as client:
                yield client
        finally:
            self._mcp_tasks.discard(task)

    def cancel_mcp(self) -> None:
        for task in tuple(self._mcp_tasks):
            task.cancel()

    def cancel_all(self) -> None:
        """Abort every request in progress, including ones waiting to retry."""
        self.cancel_mcp()
        for flight in list(self._flights):
            flight.aborted = True
            if flight.task is not None:
                flight.task.cancel()

    def go_offline(self) -> None:
        """Abort every request in progress and drop the connection pool, so no idle
        keep-alive socket stays open while offline. Call on the event loop thread; the
        next request after going back online opens a fresh client."""
        self.cancel_all()
        client, self._client = self._client, None
        if client is not None:
            closing = asyncio.get_running_loop().create_task(self._close_client(client))
            self._closing.add(closing)
            closing.add_done_callback(self._closing.discard)

    async def aclose(self) -> None:
        self.cancel_all()
        client, self._client = self._client, None
        if client is not None:
            await self._close_client(client)
        if self._closing:
            await asyncio.gather(*self._closing, return_exceptions=True)

    async def _close_client(self, client: httpx.AsyncClient) -> None:
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT_S):
                await client.aclose()
        except TimeoutError:
            log.warning("Closing the network client timed out.")

    # -- checks ------------------------------------------------------------

    def _check_model(self, url: httpx.URL, provider: str) -> None:
        """Same rules as a provider request, against the model hosts only."""
        host, path = (url.host or "").lower(), url.path or "/"
        refusal: EgressRefused | None = None
        if self._mode() is NetworkMode.OFFLINE:
            refusal = BlockedByNetworkMode()
        elif (
            url.scheme != "https"
            or host not in self._model_hosts
            or url.port not in (None, 443)
            or url.userinfo
        ):
            refusal = HostNotAllowed(host)
        if refusal is not None:
            self._refuse("GET", host, path, provider, refusal)

    def _llm_mode_refusal(self) -> EgressRefused | None:
        mode = self._mode()
        if mode is NetworkMode.OFFLINE:
            return BlockedByNetworkMode(
                hint="Switch the network mode to Hybrid in Settings to use AI."
            )
        if mode is NetworkMode.SYNC:
            return LlmNeedsHybrid()
        return None

    def _check_llm(self, method: str, host: str, path: str, url: httpx.URL, provider: str) -> None:
        refusal = self._llm_mode_refusal()
        if refusal is None and (
            url.scheme != "https"
            or host not in self._llm_hosts
            or url.port not in (None, 443)
            or url.userinfo
        ):
            refusal = HostNotAllowed(host)
        if refusal is not None:
            self._refuse(method, host, path, provider, refusal)

    def _check(self, method: str, host: str, path: str, url: httpx.URL, provider: str) -> None:
        refusal: EgressRefused | None = None
        if self._mode() is NetworkMode.OFFLINE:
            refusal = BlockedByNetworkMode()
        elif (
            url.scheme != "https"
            or host not in self._allowlist
            or url.port not in (None, 443)
            or url.userinfo
        ):
            refusal = HostNotAllowed(host)
        if refusal is not None:
            self._refuse(method, host, path, provider, refusal)

    def _refuse(
        self, method: str, host: str, path: str, provider: str, refusal: EgressRefused
    ) -> NoReturn:
        self._db.audit(
            "egress_blocked",
            "refused",
            host,
            {
                "method": method,
                "host": host,
                "path": path,
                "provider": provider,
                "reason": refusal.code,
            },
        )
        raise refusal

    # -- sending -----------------------------------------------------------

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            # Never follow a redirect (it could leave the allowlist) or read proxy env vars.
            self._client = httpx.AsyncClient(follow_redirects=False, trust_env=False)
        return self._client

    def _audit(
        self, method: str, host: str, path: str, provider: str, ms: int, **extra: Any
    ) -> None:
        self._db.audit(
            "egress",
            "request",
            host,
            {"method": method, "host": host, "path": path, "provider": provider, "ms": ms, **extra},
        )

    async def _send(
        self,
        method: str,
        url: str,
        host: str,
        path: str,
        provider: str,
        params: Mapping[str, Any] | None,
        headers: Mapping[str, str] | None,
        timeout: float,
        *,
        content: bytes | None = None,
        llm: bool = False,
    ) -> httpx.Response:
        last_problem = "no response"
        for attempt in range(MAX_ATTEMPTS):
            # The mode may have changed while we were backing off.
            changed = self._llm_mode_refusal() if llm else None
            if not llm and self._mode() is NetworkMode.OFFLINE:
                changed = BlockedByNetworkMode()
            if changed is not None:
                self._refuse(method, host, path, provider, changed)
            started = time.monotonic()
            retry_after: float | None = None
            try:
                response = await self._http().request(
                    method, url, params=params, headers=headers, content=content, timeout=timeout
                )
            except asyncio.CancelledError:
                # Aborted (offline switch or caller): it may already have been on the wire.
                ms = round((time.monotonic() - started) * 1000)
                self._audit(method, host, path, provider, ms, status=None, error="cancelled")
                raise
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                ms = round((time.monotonic() - started) * 1000)
                self._audit(method, host, path, provider, ms, status=None, error=type(exc).__name__)
                last_problem = "could not connect"
            except httpx.HTTPError as exc:
                ms = round((time.monotonic() - started) * 1000)
                self._audit(method, host, path, provider, ms, status=None, error=type(exc).__name__)
                raise ProviderError(
                    "provider.network_error",
                    f"The connection to {provider} failed.",
                    "Check your internet connection and try again.",
                ) from exc
            else:
                ms = round((time.monotonic() - started) * 1000)
                status = response.status_code
                self._audit(method, host, path, provider, ms, status=status)
                retry_after = _retry_after(response.headers)
                if status == 418:
                    raise ProviderError(
                        "provider.banned",
                        f"{provider} has temporarily blocked this computer for sending too "
                        "many requests.",
                        "Wait a while before syncing again."
                        + (
                            f" The block lasts about {retry_after:g} seconds."
                            if retry_after
                            else ""
                        ),
                    )
                if status != 429 and status < 500:
                    return response
                last_problem = "rate limited" if status == 429 else f"server error {status}"
                if retry_after is not None and retry_after > MAX_RETRY_AFTER_S:
                    raise ProviderError(
                        "provider.rate_limited" if status == 429 else "provider.unavailable",
                        f"{provider} asked Quantora to wait {retry_after:g} seconds.",
                        f"Retry-After: {retry_after:g} s. Try again after that.",
                    )
            if attempt + 1 < MAX_ATTEMPTS:
                delay = retry_after if retry_after is not None else _backoff(attempt)
                await self._sleep(delay)
        code = "provider.rate_limited" if last_problem == "rate limited" else "provider.unavailable"
        raise ProviderError(
            code,
            f"{provider} did not answer after {MAX_ATTEMPTS} tries ({last_problem}).",
            "Try again in a few minutes.",
        )
