"""The remote MCP transport. Only checked, pinned public HTTPS connections leave here."""

import asyncio
import ipaddress
import re
import socket
import time
from collections.abc import AsyncIterator, Callable
from urllib.parse import urlsplit, urlunsplit

import httpx2

from quantora_engine.core.errors import EngineError

HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}\Z")
MAX_RESPONSE = 256 * 1024
MAX_REQUESTS = 20


class McpDestinationError(EngineError):
    status = 409

    def __init__(self) -> None:
        super().__init__(
            "mcp.destination", "Use the exact public HTTPS MCP endpoint, without redirects."
        )


def normalize_endpoint(value: str) -> str:
    if not value.isascii() or any(c.isspace() or ord(c) < 32 for c in value) or "\\" in value:
        raise McpDestinationError()
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        raise McpDestinationError() from None
    if (
        parsed.scheme != "https"
        or not HOST.fullmatch(host)
        or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
        or port not in (None, 443)
        or "@" in parsed.netloc
        or "?" in value
        or "#" in value
    ):
        raise McpDestinationError()
    return str(httpx2.URL(urlunsplit(("https", host, parsed.path or "/", "", ""))))


async def public_ip(host: str) -> str:
    """Resolve once per session and use the checked address for the actual TCP connection."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    except (OSError, ValueError):
        raise McpDestinationError() from None
    for address in addresses:
        candidates = [address]
        if isinstance(address, ipaddress.IPv6Address):
            if address.ipv4_mapped is not None:
                candidates.append(address.ipv4_mapped)
            # Transition/translation ranges can encode a non-public IPv4 peer.
            if (
                address in ipaddress.IPv6Network("64:ff9b::/96")
                or address in ipaddress.IPv6Network("64:ff9b:1::/48")
                or address.sixtofour is not None
                or address.teredo is not None
            ):
                raise McpDestinationError()
        if any(
            not candidate.is_global or candidate.is_multicast or candidate.is_reserved
            for candidate in candidates
        ):
            raise McpDestinationError()
    if not addresses:
        raise McpDestinationError()
    # Prefer IPv4 where both families are available so a missing IPv6 route doesn't break it.
    return str(min(addresses, key=lambda address: address.version))


class _BoundedStream(httpx2.AsyncByteStream):
    def __init__(self, response: httpx2.Response, guard: Callable[[], None]) -> None:
        self.response = response
        self.guard = guard

    async def __aiter__(self) -> AsyncIterator[bytes]:
        seen = 0
        async for chunk in self.response.aiter_raw():
            self.guard()
            seen += len(chunk)
            if seen > MAX_RESPONSE:
                raise EngineError(
                    "mcp.response_too_large", "The MCP response exceeded its size limit."
                )
            yield chunk

    async def aclose(self) -> None:
        await self.response.aclose()


class McpTransport(httpx2.AsyncBaseTransport):
    """Reject every SDK request outside the endpoint and retain TLS identity on the pinned IP."""

    def __init__(
        self,
        endpoint: str,
        peer: str,
        guard: Callable[[], None],
        audit: Callable[[str, int, int | None, str | None], None],
        token: str | None,
    ) -> None:
        self.endpoint = httpx2.URL(endpoint)
        self.peer = peer
        self.guard = guard
        self.audit = audit
        self.token = token
        self.requests = 0
        self.inner = httpx2.AsyncHTTPTransport(
            trust_env=False,
            limits=httpx2.Limits(max_connections=3, max_keepalive_connections=2),
        )

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        started = time.monotonic()
        status = None
        outcome = None
        try:
            self.guard()
            self.requests += 1
            if (
                request.url != self.endpoint
                or request.method not in {"GET", "POST", "DELETE"}
                or self.requests > MAX_REQUESTS
            ):
                raise McpDestinationError()
            headers = httpx2.Headers(request.headers)
            headers["Host"] = self.endpoint.host
            headers["Accept-Encoding"] = "identity"
            for name in ("Authorization", "Proxy-Authorization", "Cookie"):
                if name in headers:
                    del headers[name]
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            pinned = httpx2.Request(
                request.method,
                request.url.copy_with(host=self.peer),
                headers=headers,
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": self.endpoint.host},
            )
            response = await self.inner.handle_async_request(pinned)
            status = response.status_code
            if (
                response.is_redirect
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                await response.aclose()
                raise McpDestinationError()
            return httpx2.Response(
                status,
                headers=response.headers,
                stream=_BoundedStream(response, self.guard),
            )
        except BaseException as exc:
            outcome = type(exc).__name__
            raise
        finally:
            self.audit(request.method, round((time.monotonic() - started) * 1000), status, outcome)

    async def aclose(self) -> None:
        await self.inner.aclose()
