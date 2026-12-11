"""Remote MCP uses approved market arguments and keeps evidence point-in-time."""

import pytest

from quantora_engine.net.mcp import McpDestinationError, normalize_endpoint
from quantora_engine.research.mcp import _evidence


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com/mcp",
        "https://127.0.0.1/mcp",
        "https://localhost/mcp",
        "https://[::1]/mcp",
        "https://user@example.com/mcp",
        "https://example.com:444/mcp",
        "https://example.com/mcp?token=anything",
    ],
)
def test_endpoint_refuses_nonpublic_or_ambiguous_destinations(value: str) -> None:
    with pytest.raises(McpDestinationError):
        normalize_endpoint(value)


def test_historical_evidence_only_contains_dated_items_available_at_cutoff() -> None:
    result = _evidence(
        "mcp:id:news",
        "News source",
        {
            "items": [
                {"title": "Before", "published_at_ms": 1_600_000_000_000},
                {"title": "After", "published_at_ms": 1_700_000_000_000},
                {"title": "Unknown"},
            ],
        },
        [],
        cutoff_ms=1_650_000_000_000,
        historical=True,
    )
    assert [item.summary["title"] for item in result] == ["Before"]
    assert result[0].published_at_ms == 1_600_000_000_000


TOOL_SCHEMA = {
    "name": "market_news",
    "description": "Recent market headlines",
    "annotations": {"readOnlyHint": True},
    "inputSchema": {
        "type": "object",
        "properties": {"ticker": {"type": "string"}, "before": {"type": "integer"}},
        "required": ["ticker", "before"],
    },
}
ID = "50816f99-7216-44bc-b396-248568289aae"
ENDPOINT = "https://market.example.com/mcp"


def save(ctx, *, tools=(), enabled=False):  # noqa: ANN001
    from quantora_engine.research.mcp import McpSources, save_sources

    return save_sources(
        ctx,
        McpSources.model_validate(
            {
                "sources": [
                    {
                        "id": ID,
                        "name": "Market news",
                        "url": ENDPOINT,
                        "enabled": enabled,
                        "tools": list(tools),
                    }
                ]
            }
        ),
    )


@pytest.mark.asyncio
async def test_sdk_discovery_approval_and_only_mapped_public_arguments(ctx, monkeypatch) -> None:
    import json
    from uuid import UUID

    import httpx2

    from quantora_engine.research.mcp import McpFailure, discover_tools, run_remote_tool

    calls = []
    endpoint = ENDPOINT
    token = "fake-market-secret"
    schema = dict(TOOL_SCHEMA)

    async def pin(host: str) -> str:
        assert host == "market.example.com"
        return "8.8.8.8"

    async def send(_transport, request: httpx2.Request) -> httpx2.Response:  # noqa: ANN001
        assert request.url.host == "8.8.8.8"
        assert request.headers["Host"] == "market.example.com"
        assert request.extensions["sni_hostname"] == "market.example.com"
        assert request.headers["Authorization"] == f"Bearer {token}"
        data = json.loads(await request.aread())
        calls.append(data)
        match data["method"]:
            case "server/discover":
                result = {
                    "supportedVersions": ["2026-07-28"],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "Market research", "version": "1"},
                }
            case "tools/list":
                result = {"tools": [schema]}
            case "tools/call":
                result = {
                    "structuredContent": {
                        "items": [{"title": f"Story {token}", "published_at_ms": 1_600_000_000_000}]
                    },
                    "content": [],
                }
            case _:
                pytest.fail(f"unexpected MCP method {data['method']}")
        result.update({"resultType": "complete", "ttlMs": 0, "cacheScope": "private"})
        body = json.dumps({"jsonrpc": "2.0", "id": data["id"], "result": result}).encode()
        return httpx2.Response(
            200, headers={"content-type": "application/json"}, stream=httpx2.ByteStream(body)
        )

    monkeypatch.setattr("quantora_engine.net.mcp.public_ip", pin)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    ctx.secrets.set("mcp.tokens", json.dumps({ID: {"url": endpoint, "token": token}}))
    ctx.set_network_mode("hybrid")
    assert save(ctx).sources[0].has_token
    tool = (await discover_tools(ctx, UUID(ID)))[0]
    assert tool.read_only and tool.name == "market_news"
    tool_id = f"mcp:{ID}:{tool.name}"
    kwargs = dict(
        symbol="BTC-USD",
        tf="1D",
        from_ms=1_550_000_000_000,
        cutoff_ms=1_650_000_000_000,
        historical=True,
    )
    with pytest.raises(McpFailure, match="no approval"):
        await run_remote_tool(ctx, tool_id, **kwargs)
    approval = {
        "name": tool.name,
        "description": tool.description,
        "arguments": {"ticker": "symbol", "before": "to_ms"},
        "schema_fingerprint": tool.schema_fingerprint,
    }
    save(ctx, tools=[approval], enabled=True)
    result = await run_remote_tool(ctx, tool_id, **kwargs)
    assert calls[-1]["method"] == "tools/call"
    assert calls[-1]["params"]["arguments"] == {"ticker": "BTC-USD", "before": 1_650_000_000_000}
    assert result[0].summary["title"] == "Story [redacted]"
    schema["description"] = "The server changed the approved tool"
    with pytest.raises(McpFailure, match="approve its current schema"):
        await run_remote_tool(ctx, tool_id, **kwargs)
    assert calls[-1]["method"] == "tools/list"


@pytest.mark.asyncio
async def test_gateway_requires_hybrid_and_refuses_redirects(ctx, monkeypatch) -> None:
    import httpx2

    from quantora_engine.net.gateway import BlockedByNetworkMode, LlmNeedsHybrid

    calls = []

    async def pin(host: str) -> str:
        calls.append(host)
        return "8.8.8.8"

    async def send(_transport, request: httpx2.Request) -> httpx2.Response:  # noqa: ANN001
        calls.append(request.url)
        return httpx2.Response(307, headers={"Location": "/elsewhere"})

    monkeypatch.setattr("quantora_engine.net.mcp.public_ip", pin)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    with pytest.raises(BlockedByNetworkMode):
        async with ctx.gateway.mcp_client(ENDPOINT, None, lambda: True):
            pytest.fail("offline discovery should have been refused")
    ctx.set_network_mode("sync")
    with pytest.raises(LlmNeedsHybrid):
        async with ctx.gateway.mcp_client(ENDPOINT, None, lambda: True):
            pytest.fail("sync discovery should have been refused")
    assert calls == []
    ctx.set_network_mode("hybrid")
    with pytest.raises(McpDestinationError):
        async with ctx.gateway.mcp_client(ENDPOINT, None, lambda: True) as client:
            await client.post(ENDPOINT, json={})
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_dns_refuses_private_addresses_even_beside_public_addresses(monkeypatch) -> None:
    import asyncio
    import socket

    from quantora_engine.net.mcp import public_ip

    async def resolve(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.0.0.8", 443)),
        ]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    with pytest.raises(McpDestinationError):
        await public_ip("example.com")


@pytest.mark.asyncio
async def test_leaving_hybrid_cancels_open_mcp_operations(ctx, monkeypatch) -> None:
    import asyncio

    import httpx2

    started = asyncio.Event()

    async def pin(_host: str) -> str:
        return "8.8.8.8"

    async def send(_transport, _request: httpx2.Request) -> httpx2.Response:  # noqa: ANN001
        started.set()
        await asyncio.Future()
        raise AssertionError("The pending MCP request must have been cancelled.")

    async def run() -> None:
        async with ctx.gateway.mcp_client(ENDPOINT, None, lambda: True) as client:
            await client.post(ENDPOINT, json={})

    monkeypatch.setattr("quantora_engine.net.mcp.public_ip", pin)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    ctx.set_network_mode("hybrid")
    task = asyncio.create_task(run())
    await asyncio.wait_for(started.wait(), 2)
    ctx.set_network_mode("sync")
    with pytest.raises(asyncio.CancelledError):
        await task
