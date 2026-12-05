"""Opt-in recorder for the Binance fixtures. Never run by tests.

    uv run python tests/fixtures/record_binance.py

Uses the public, keyless endpoints and keeps only a few rows so the fixtures stay small.
"""

import json
from pathlib import Path

import httpx

BASE = "https://data-api.binance.vision/api/v3"
OUT = Path(__file__).parent / "binance"
SYMBOLS = ("BTCUSDT", "ETHBTC", "BNBUSDC", "EURUSDT", "LUNAUSDT", "BTCEUR")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    with httpx.Client(timeout=30) as client:
        klines = client.get(
            f"{BASE}/klines",
            params={
                "symbol": "BTCUSDT",
                "interval": "1h",
                "startTime": 1_700_000_000_000,
                "limit": 6,
            },
        )
        klines.raise_for_status()
        rows = klines.json()
        (OUT / "klines_page1.json").write_text(json.dumps(rows[:3]))
        (OUT / "klines_page2.json").write_text(json.dumps(rows[3:]))
        info = client.get(f"{BASE}/exchangeInfo")
        info.raise_for_status()
        data = info.json()
        keep = [s for s in data["symbols"] if s["symbol"] in SYMBOLS]
        data["symbols"] = [
            {k: v for k, v in s.items() if k in KEEP_KEYS} | {"filters": _price_filter(s)}
            for s in keep
        ]
        data = {"timezone": data["timezone"], "symbols": data["symbols"]}
        (OUT / "exchangeInfo_small.json").write_text(json.dumps(data))


KEEP_KEYS = {"symbol", "status", "baseAsset", "quoteAsset", "baseAssetPrecision", "quotePrecision"}


def _price_filter(symbol: dict) -> list[dict]:  # type: ignore[type-arg]
    return [f for f in symbol["filters"] if f["filterType"] == "PRICE_FILTER"]


if __name__ == "__main__":
    main()
