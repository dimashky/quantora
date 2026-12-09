"""An httpx transport that sends every request through the EgressGateway.

The language-model SDK is given a client built here, so none of its traffic can bypass the
network mode, the host allowlist, the audit log, or the offline switch.
"""

import httpx

from quantora_engine.net.gateway import EgressGateway

# The gateway's httpx client already decoded the body, so these no longer describe it.
_DROP = frozenset({"content-encoding", "content-length", "transfer-encoding"})


class GatewayTransport(httpx.AsyncBaseTransport):
    def __init__(self, gateway: EgressGateway, provider: str = "openai") -> None:
        self._gateway = gateway
        self._provider = provider

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        got = await self._gateway.request_llm(
            request.method,
            str(request.url),
            provider=self._provider,
            content=body or None,
            headers=dict(request.headers),
            timeout=_timeout(request),
        )
        headers = [(k, v) for k, v in got.headers.multi_items() if k.lower() not in _DROP]
        return httpx.Response(got.status_code, headers=headers, content=got.content)


def _timeout(request: httpx.Request) -> float:
    raw = request.extensions.get("timeout") or {}
    values = [v for v in raw.values() if isinstance(v, int | float)]
    return float(max(values)) if values else 120.0


def make_llm_client(gateway: EgressGateway, provider: str = "openai") -> httpx.AsyncClient:
    """No redirects, no proxy environment variables, no SDK-side retries (the gateway retries)."""
    return httpx.AsyncClient(
        transport=GatewayTransport(gateway, provider),
        follow_redirects=False,
        trust_env=False,
    )
