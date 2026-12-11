"""Settings and explicit discovery for remote market-research sources."""

from uuid import UUID

from fastapi import APIRouter

from quantora_engine.api.deps import Ctx
from quantora_engine.research.mcp import (
    DiscoveredTool,
    McpSources,
    McpSourcesOut,
    Strict,
    discover_tools,
    get_sources,
    save_sources,
)

router = APIRouter(prefix="/mcp", tags=["mcp"])


class DiscoverIn(Strict):
    id: UUID


class DiscoverOut(Strict):
    tools: list[DiscoveredTool]


@router.get("/sources")
def sources(ctx: Ctx) -> McpSourcesOut:
    return get_sources(ctx)


@router.put("/sources")
def update_sources(body: McpSources, ctx: Ctx) -> McpSourcesOut:
    return save_sources(ctx, body)


@router.post("/discover")
async def discover(body: DiscoverIn, ctx: Ctx) -> DiscoverOut:
    return DiscoverOut(tools=await discover_tools(ctx, body.id))
