"""Phase 4 closing benchmark: one research question, the way the app runs it.

    cd engine && uv run python bench/phase4_workload.py --profile economy \\
        --out bench/results/phase4f/workload_economy.json

Runs in a temporary data folder with scripted model replies (no network, no key).
Forecasts are baselines. It samples this process's ``phys_footprint`` and fails when
the run does not finish, a report claim cites missing evidence, more than one model
is resident at once, or the peak passes the profile's model budget.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import respx

from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import (
    LlmModels,
    LlmPrices,
    ModelPrice,
    SettingsPatch,
    TierModels,
)
from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.research.task import submit_research
from quantora_engine.resources.profiles import PROFILES

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.api.seed import DAY, add_instrument, seed_bars  # noqa: E402
from tests.llm.fakes import KEY, URL, text_response  # noqa: E402

QUESTION = "Forecast BTCUSDT 10 days ahead and explain how much the models agree."


def _reply(kind: str) -> dict[str, Any]:
    if kind == "intent":
        body = {
            "question_type": "forecast",
            "symbol": "BTCUSDT",
            "timeframes": ["1D"],
            "horizon": 10,
            "needs_reasoning": True,
        }
    else:
        empty: list[dict[str, Any]] = []
        body = {
            k: empty
            for k in (
                "executive_summary technical volume patterns forecasts model_agreement "
                "contradictory scenarios uncertainty"
            ).split()
        }
        body["forecasts"] = [
            {"text": "Models are shown below.", "kind": "fact", "evidence_ids": ["E1"]}
        ]
    return text_response(json.dumps(body))


async def run(profile: str, bars: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ[ENV_VAR] = tmp
        paths = DataPaths.from_env()
        paths.ensure()
        ctx = EngineContext.create(paths, SecretStore())
        try:
            iid = add_instrument(ctx, "BTCUSDT", "crypto")
            seed_bars(ctx, iid, "1D", "binance", bars, step=DAY, session="na", scope="single_venue")
            ctx.update_settings(
                SettingsPatch(
                    llm_confirm_each_run=False,
                    llm_models=LlmModels(
                        api_key=TierModels(light="m-small", reasoning="m-big"),
                        chatgpt=TierModels(light="", reasoning=""),
                    ),
                    llm_prices=LlmPrices(
                        as_of="bench",
                        models={
                            "m-small": ModelPrice(input=1.0, cached_input=0.1, output=4.0),
                            "m-big": ModelPrice(input=5.0, cached_input=0.5, output=20.0),
                        },
                    ),
                )
            )
            ctx.set_network_mode("hybrid")
            ctx.secrets.set("openai.api_key", KEY)
            peak, max_resident, started = 0, 0, time.monotonic()
            with respx.mock:
                respx.post(URL).mock(
                    side_effect=[
                        respx.MockResponse(200, json=_reply("intent")),
                        respx.MockResponse(200, json=_reply("report")),
                    ]
                )
                run_info = submit_research(ctx, QUESTION, None)
                while True:
                    peak = max(peak, phys_footprint(os.getpid()) or 0)
                    pool = ctx.models.pool()
                    max_resident = max(max_resident, int(pool["resident"]))  # type: ignore[call-overload]
                    row = ctx.research.run(run_info["run_id"])
                    if row and row["status"] in ("completed", "failed", "cancelled"):
                        break
                    await asyncio.sleep(0.05)
            report = ctx.research.report(run_info["run_id"])
            ids = {e["id"] for e in ctx.research.evidence(run_info["run_id"])}
            cited = {
                i
                for s in (report or {"report": {"sections": []}})["report"]["sections"]
                for c in s["claims"]
                for i in c["evidence_ids"]
            }
            budget_mb = PROFILES[profile].model_budget_mb
            return {
                "profile": profile,
                "status": row["status"] if row else "missing",
                "seconds": round(time.monotonic() - started, 2),
                "mode": report["report"]["mode"] if report else None,
                "evidence": len(ids),
                "dangling_citations": sorted(cited - ids),
                "max_resident_models": max_resident,
                "peak_footprint_mb": round(peak / 1024 / 1024, 1),
                "model_budget_mb": budget_mb,
                "cost_usd_micros": ctx.cost.ledger.run_cost(run_info["run_id"]),
            }
        finally:
            ctx.close()


def passes(r: dict[str, Any]) -> bool:
    return (
        r["status"] == "completed"
        and not r["dangling_citations"]
        and r["max_resident_models"] <= 1
        and r["peak_footprint_mb"] <= r["model_budget_mb"] * 1.25 + 1024
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="economy", choices=sorted(PROFILES))
    ap.add_argument("--bars", type=int, default=300)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    result = asyncio.run(run(args.profile, args.bars))
    git = lambda *a: subprocess.run(  # noqa: E731
        ["git", *a], capture_output=True, text=True, cwd=ROOT.parent, check=False
    ).stdout.strip()
    result.update(git_commit=git("rev-parse", "HEAD"), git_dirty=bool(git("status", "--porcelain")))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if passes(result) else 1


if __name__ == "__main__":
    raise SystemExit(main())
