"""Print the engine's OpenAPI schema as stable JSON (no server, no network)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from typing import Any

from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore


async def build_schema() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="quantora-openapi-") as tmp:
        os.environ[ENV_VAR] = tmp
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        try:
            return create_app(ctx, "x" * 64, lambda: 0).openapi()
        finally:
            await ctx.queue.shutdown(timeout_s=1)
            await ctx.gateway.aclose()
            ctx.bus.close()
            ctx.close()


def main() -> int:
    schema = asyncio.run(build_schema())
    sys.stdout.write(json.dumps(schema, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
