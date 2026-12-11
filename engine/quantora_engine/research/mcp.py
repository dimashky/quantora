"""Approved remote market context. Tools receive only configured public chart fields."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.core.secrets import mcp_tokens
from quantora_engine.net.mcp import McpDestinationError, normalize_endpoint
from quantora_engine.store.sqlite import AuditEntry

if TYPE_CHECKING:
    from mcp import Client

    from quantora_engine.context import EngineContext

SETTING = "mcp_sources"
SECRET = "mcp.tokens"
MAX_TOOLS = 50
MAX_PAGES = 5
TIME_LIMIT = 12.0
TEXT_LIMIT = 1_800
MAX_ITEMS = 6
MARKET_SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,29}\Z")
MarketField = Literal["symbol", "timeframe", "from_date", "to_date", "from_ms", "to_ms"]


class McpFailure(EngineError):
    status = 409


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApprovedTool(Strict):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.-]+$")
    description: str = Field(default="", max_length=500)
    arguments: dict[str, MarketField] = Field(max_length=12)
    schema_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class McpSource(Strict):
    id: UUID
    name: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=2_048)
    enabled: bool = False
    tools: list[ApprovedTool] = Field(default_factory=list, max_length=MAX_TOOLS)

    @field_validator("url")
    @classmethod
    def public_endpoint(cls, value: str) -> str:
        try:
            return normalize_endpoint(value)
        except McpDestinationError as exc:
            raise ValueError(exc.message) from None

    @model_validator(mode="after")
    def unique_tools(self) -> Self:
        if len({tool.name for tool in self.tools}) != len(self.tools):
            raise ValueError("Approve each MCP tool only once.")
        if self.enabled and not self.tools:
            raise ValueError("Approve a tool before enabling its research source.")
        return self


class McpSourceOut(McpSource):
    has_token: bool


class McpSources(Strict):
    sources: list[McpSource] = Field(max_length=10)

    @model_validator(mode="after")
    def unique_sources(self) -> Self:
        if len({source.id for source in self.sources}) != len(self.sources):
            raise ValueError("Use a distinct ID for each MCP source.")
        return self


class McpSourcesOut(Strict):
    sources: list[McpSourceOut]


class DiscoveredTool(Strict):
    name: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool
    schema_fingerprint: str


@dataclass(frozen=True)
class RemoteTool:
    id: str
    name: str
    description: str


@dataclass(frozen=True)
class ExternalEvidence:
    tool: str
    source: str
    summary: dict[str, Any]
    published_at_ms: int | None


def _sources(ctx: EngineContext) -> list[McpSource]:
    return McpSources.model_validate({"sources": ctx.app_db.get_setting(SETTING, [])}).sources


def _source(ctx: EngineContext, source_id: UUID) -> McpSource:
    for source in _sources(ctx):
        if source.id == source_id:
            return source
    raise NotFound("That MCP research source was removed.", code="mcp.not_found")


def _token(ctx: EngineContext, source: McpSource) -> str | None:
    saved = ctx.secrets.get(SECRET)
    if saved is None:
        return None
    record = mcp_tokens(saved).get(str(source.id))
    if record is not None and record["url"] == source.url:
        return record["token"]
    return None


def get_sources(ctx: EngineContext) -> McpSourcesOut:
    return McpSourcesOut(
        sources=[
            McpSourceOut(**source.model_dump(), has_token=_token(ctx, source) is not None)
            for source in _sources(ctx)
        ]
    )


def save_sources(ctx: EngineContext, sources: McpSources) -> McpSourcesOut:
    ctx.app_db.set_settings(
        {SETTING: sources.model_dump(mode="json")["sources"]},
        audit=AuditEntry("settings", "mcp_sources_updated", detail={"count": len(sources.sources)}),
    )
    return get_sources(ctx)


def approved_tools(ctx: EngineContext) -> list[RemoteTool]:
    return [
        RemoteTool(f"mcp:{source.id}:{tool.name}", tool.name, f"{source.name}: {tool.description}")
        for source in _sources(ctx)
        if source.enabled
        for tool in source.tools
    ]


def _is_current(ctx: EngineContext, source: McpSource, token: str | None) -> bool:
    return source in _sources(ctx) and token == _token(ctx, source)


@asynccontextmanager
async def _open(ctx: EngineContext, source: McpSource, token: str | None) -> AsyncIterator[Client]:
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    # These dependencies can otherwise log protocol messages, endpoint URLs, and bodies.
    for namespace in ("mcp", "httpx2", "httpcore2"):
        logger = logging.getLogger(namespace)
        if not logger.handlers:
            logger.addHandler(logging.NullHandler())
        logger.propagate = False
    failure: EngineError | None = None
    try:
        async with asyncio.timeout(TIME_LIMIT):
            async with ctx.gateway.mcp_client(
                source.url, token, lambda: _is_current(ctx, source, token)
            ) as http_client:
                transport = streamable_http_client(
                    source.url,
                    http_client=http_client,
                    max_sse_event_size=64 * 1024,
                )
                async with Client(
                    transport, read_timeout_seconds=5, input_required_max_rounds=0
                ) as client:
                    try:
                        yield client
                    except EngineError as exc:
                        # Let SDK task groups unwind before returning the domain error.
                        failure = exc
    except EngineError:
        raise
    except Exception:
        raise McpFailure("mcp.unavailable", "The approved MCP source could not respond.") from None
    if failure is not None:
        raise failure


async def _catalogue(client: Client, url: str, token: str | None) -> list[DiscoveredTool]:
    catalogue: list[DiscoveredTool] = []
    cursor = None
    for _ in range(MAX_PAGES):
        page = await client.list_tools(cursor=cursor)
        for tool in page.tools:
            definition = json.dumps(
                {"url": url, "tool": tool.model_dump(mode="json")},
                sort_keys=True,
                separators=(",", ":"),
            )
            if token and token in definition:
                continue  # never return unexpectedly echoed credentials to Settings
            fingerprint = hashlib.sha256(definition.encode()).hexdigest()
            read_only = tool.annotations is not None and tool.annotations.read_only_hint is True
            catalogue.append(
                DiscoveredTool(
                    name=tool.name,
                    description=(tool.description or "")[:500],
                    input_schema=tool.input_schema,
                    read_only=read_only,
                    schema_fingerprint=fingerprint,
                )
            )
            if len(catalogue) == MAX_TOOLS:
                return catalogue
        cursor = page.next_cursor
        if not cursor:
            break
    return catalogue


async def discover_tools(ctx: EngineContext, source_id: UUID) -> list[DiscoveredTool]:
    source = _source(ctx, source_id)
    token = _token(ctx, source)
    async with _open(ctx, source, token) as client:
        return await _catalogue(client, source.url, token)


def _args(
    tool: ApprovedTool, remote: DiscoveredTool, values: dict[MarketField, str | int]
) -> dict[str, Any]:
    from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

    schema = remote.input_schema
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if (
        not remote.read_only
        or remote.schema_fingerprint != tool.schema_fingerprint
        or schema.get("type") != "object"
        or not isinstance(props, dict)
        or not isinstance(required, list)
        or any(not isinstance(key, str) or key not in tool.arguments for key in required)
    ):
        raise McpFailure(
            "mcp.approval_changed", "Review the MCP tool and approve its current schema."
        )
    args: dict[str, Any] = {}
    # The remote schema never controls resolution of files or external schemas; only validate
    # explicitly supported primitive fields, using locally computed values.
    keywords = {"type", "enum", "const", "minLength", "maxLength", "minimum", "maximum"}
    for key, field in tool.arguments.items():
        spec = props.get(key)
        value = values[field]
        if not isinstance(spec, dict) or spec.get("type") not in (
            ("integer", "number") if isinstance(value, int) else ("string",)
        ):
            raise McpFailure(
                "mcp.invalid_mapping", "The approved market field doesn't fit the tool."
            )
        primitive = {key: value for key, value in spec.items() if key in keywords}
        if not Draft202012Validator(primitive).is_valid(value):
            raise McpFailure(
                "mcp.invalid_mapping", "The approved market field doesn't fit the tool."
            )
        args[key] = value
    return args


def _published_at(item: dict[str, Any]) -> int | None:
    millis = item.get("published_at_ms")
    if isinstance(millis, int) and not isinstance(millis, bool) and 10**11 <= millis < 10**14:
        return millis
    for key in ("published_at", "publishedAt", "publication_time"):
        value = item.get(key)
        if not isinstance(value, str):
            continue
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is not None:
                return int(date.timestamp() * 1000)
        except (ValueError, OverflowError, OSError):
            continue
    return None


def _compact(value: Any, depth: int = 0, secret: str | None = None) -> Any:
    if isinstance(value, str):
        return (value.replace(secret, "[redacted]") if secret else value)[:TEXT_LIMIT]
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if depth < 2 and isinstance(value, dict):
        return {
            (key.replace(secret, "[redacted]") if secret else key)[:80]: _compact(
                item, depth + 1, secret
            )
            for key, item in list(value.items())[:12]
        }
    if depth < 2 and isinstance(value, list):
        return [_compact(item, depth + 1, secret) for item in value[:6]]
    return None


def _evidence(
    tool_id: str,
    source: str,
    structured: Any,
    texts: list[str],
    *,
    cutoff_ms: int,
    historical: bool,
    secret: str | None = None,
) -> list[ExternalEvidence]:
    records: list[Any] = []
    if isinstance(structured, dict):
        records = next(
            (
                structured[key]
                for key in ("items", "results", "articles", "data")
                if isinstance(structured.get(key), list)
            ),
            [structured],
        )
    elif isinstance(structured, list):
        records = structured
    else:
        for text in texts[:MAX_ITEMS]:
            try:
                record = json.loads(text)
            except (ValueError, RecursionError):
                record = {"text": text}
            if isinstance(record, dict) and isinstance(record.get("items"), list):
                records.extend(record["items"])
            elif isinstance(record, list):
                records.extend(record)
            elif isinstance(record, dict):
                records.append(record)
    evidence: list[ExternalEvidence] = []
    for record in records[:30]:
        if not isinstance(record, dict):
            continue
        published = _published_at(record)
        if (published is None and historical) or (published is not None and published > cutoff_ms):
            continue
        summary = _compact(record, secret=secret)
        if len(json.dumps(summary, ensure_ascii=False)) > TEXT_LIMIT:
            # Preserve item-level provenance while reducing deep or wide provider responses.
            summary = {"text": json.dumps(summary, ensure_ascii=False)[:TEXT_LIMIT]}
        evidence.append(ExternalEvidence(tool_id, source, summary, published))
        if len(evidence) == MAX_ITEMS:
            break
    return evidence


async def run_remote_tool(
    ctx: EngineContext,
    tool_id: str,
    *,
    symbol: str,
    tf: str,
    from_ms: int,
    cutoff_ms: int,
    historical: bool,
) -> list[ExternalEvidence]:
    from mcp_types import TextContent

    if not MARKET_SYMBOL.fullmatch(symbol):
        raise McpFailure("mcp.symbol_private", "The chart has no approved public market symbol.")
    try:
        prefix, source_key, tool_name = tool_id.split(":", 2)
        source = _source(ctx, UUID(source_key))
    except ValueError:
        raise McpFailure("mcp.unapproved", "The requested MCP tool has no approval.") from None
    approved = next((entry for entry in source.tools if entry.name == tool_name), None)
    if prefix != "mcp" or not source.enabled or approved is None:
        raise McpFailure("mcp.unapproved", "The requested MCP tool has no approval.")
    values: dict[MarketField, str | int] = {
        "symbol": symbol,
        "timeframe": tf,
        "from_date": datetime.fromtimestamp(from_ms / 1000, UTC).date().isoformat(),
        "to_date": datetime.fromtimestamp(cutoff_ms / 1000, UTC).date().isoformat(),
        "from_ms": from_ms,
        "to_ms": cutoff_ms,
    }
    token = _token(ctx, source)
    async with _open(ctx, source, token) as client:
        catalogue = await _catalogue(client, source.url, token)
        remote = next((tool for tool in catalogue if tool.name == tool_name), None)
        if remote is None:
            raise McpFailure("mcp.unavailable", "The approved MCP tool is no longer available.")
        result = await client.call_tool(tool_name, _args(approved, remote, values))
        if result.is_error:
            raise McpFailure("mcp.tool_failed", "The approved MCP tool returned an error.")
        return _evidence(
            tool_id,
            source.name,
            result.structured_content,
            [block.text for block in result.content if isinstance(block, TextContent)],
            cutoff_ms=cutoff_ms,
            historical=historical,
            secret=token,
        )
