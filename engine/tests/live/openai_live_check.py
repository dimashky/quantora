"""Live OpenAI check. Run it yourself in a terminal; tests never run it.

    cd engine && uv run python -m tests.live.openai_live_check

It asks for your OpenAI API key (hidden as you type). The key is held in memory only: nothing
is read from the environment or arguments, and it is never written, printed or logged. It uses
a temporary data folder that is deleted afterwards, never your real Quantora data.

It lists the model ids your key can use, then sends one tiny request to the model ids you type
for each tier, and writes tests/live/openai_live_results.json: ids and token counts, no key.
Copy the prices for those models from OpenAI's pricing page into Settings yourself.
"""

import asyncio
import getpass
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import (
    Budget,
    LlmModels,
    LlmPrices,
    ModelPrice,
    Settings,
    TierModels,
)

RESULTS = Path(__file__).parent / "openai_live_results.json"


async def main() -> int:
    key = getpass.getpass("OpenAI API key: ").strip()
    if not key:
        print("No key entered.")
        return 1
    light = input("Light-tier model id: ").strip()
    reasoning = input("Reasoning-tier model id: ").strip()
    with tempfile.TemporaryDirectory(prefix="quantora-live-llm-") as tmp:
        os.environ[ENV_VAR] = tmp
        paths = DataPaths.from_env()
        paths.ensure()
        secrets = SecretStore()
        secrets.set("openai.api_key", key)
        ctx = EngineContext.create(paths, secrets)
        results: dict[str, Any] = {"tiers": {}}
        try:
            # Real prices are the owner's to enter; a zero price lets this check run.
            zero = ModelPrice(input=0, cached_input=0, output=0)
            ctx.settings_cache = Settings(
                network_mode="hybrid",
                llm_models=LlmModels(api_key=TierModels(light=light, reasoning=reasoning)),
                llm_prices=LlmPrices(as_of="live-check", models={light: zero, reasoning: zero}),
                budget=Budget(month_usd=1, day_usd=1, run_usd=1, call_usd=1),
            )
            for tier, purpose in (("light", "intent"), ("reasoning", "synthesis")):
                res = await ctx.llm.call(
                    purpose,  # type: ignore[arg-type]
                    [("user", "Reply with the single word: ok")],
                    max_output_tokens=16,
                    schema_version="live",
                )
                results["tiers"][tier] = {
                    "model": res.model,
                    "input_tokens": res.usage.input_tokens,
                    "output_tokens": res.usage.output_tokens,
                    "cached_tokens": res.usage.cached_tokens,
                    "reasoning_tokens": res.usage.reasoning_tokens,
                }
        finally:
            await ctx.stop()
            ctx.close()
    text = json.dumps(results, indent=2)
    if key in text:
        print("Refusing to write: the results contain the key.")
        return 1
    RESULTS.write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
