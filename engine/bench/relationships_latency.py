"""Relationships benchmark: latency of `POST /analysis/correlation` and `/analysis/regimes`.

    cd engine && uv run python bench/relationships_latency.py

Seeds random-walk bars (20,000 1h bars per instrument) into a temporary data folder (deleted
afterwards) through the real stores, then calls both endpoints in process through the real app,
several times each: correlation over 3 instruments (the case the plan names) and over 12 (the
cap), regimes over one instrument. Makes no network call and never touches your real Quantora
data. Reuses the seeding and timing helpers of `structure_latency.py`.
"""

import argparse
import json
import os
import platform
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from structure_latency import END_MS, OUT_DIR, PORT, TOKEN, _git, _seed, _time

from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.data.symbols import SymbolRef

TF = "1h"


def run(bars: int, runs: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="quantora-bench-") as tmp:
        os.environ[ENV_VAR] = tmp
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        try:
            ids = []
            for i in range(12):
                ref = SymbolRef(
                    provider="alpaca",
                    provider_symbol=f"BENCH{i}",
                    symbol=f"BENCH{i}",
                    asset_class="equity",
                    tz="America/New_York",
                )
                iid = ctx.instruments.add(ref).id
                _seed(ctx, iid, TF, bars, 100 + i)
                ids.append(iid)
            app = create_app(ctx, TOKEN, lambda: PORT)
            auth = {"Authorization": f"Bearer {TOKEN}"}
            window = {"start": END_MS - TF_MS[TF] * bars, "end": END_MS}
            result: dict[str, Any] = {"correlation": {}, "regimes": {}}
            with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
                for count in (3, 12):
                    body = {"instrument_ids": ids[:count], "tf": TF, **window}

                    def post_corr(b: dict[str, Any] = body) -> dict[str, Any]:
                        r = client.post("/analysis/correlation", json=b, headers=auth)
                        assert r.status_code == 200, r.text
                        d = r.json()
                        return {
                            "n": d["n"],
                            "aligned_bars": d["aligned_bars"],
                            "rolling_points": len(d["pair"]["rolling"]),
                        }

                    result["correlation"][f"{count} instruments"] = _time(post_corr, runs)
                rbody = {"instrument_id": ids[0], "tf": TF, **window}

                def post_regimes() -> dict[str, Any]:
                    r = client.post("/analysis/regimes", json=rbody, headers=auth)
                    assert r.status_code == 200, r.text
                    d = r.json()
                    return {
                        "segments": {k: len(v) for k, v in d["segments"].items()},
                        "current": {k: v["label"] for k, v in d["current"].items()},
                    }

                result["regimes"]["1 instrument"] = _time(post_regimes, runs)
            result["bars_per_instrument"] = bars
            result["timeframe"] = TF
        finally:
            ctx.close()
    result.update(
        machine=f"{ctx.hardware.chip}, {ctx.hardware.memsize_bytes // 2**30} GB",
        macos=platform.mac_ver()[0],
        commit=_git("rev-parse", "--short", "HEAD"),
        dirty=bool(_git("status", "--porcelain", "--", "..")),
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--bars", type=int, default=20_000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--out", type=Path, default=OUT_DIR / "relationships_latency.json")
    args = parser.parse_args()
    result = run(args.bars, args.runs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
