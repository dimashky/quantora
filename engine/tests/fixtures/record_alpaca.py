"""Opt-in recorder for the Alpaca fixtures. Never run by tests, never run automatically.

    uv run python tests/fixtures/record_alpaca.py

Needs your own Alpaca key (paper keys work). It asks for the key id, the secret (hidden as
you type) and the key type at the prompt. Nothing is read from environment variables or
arguments, and the key is sent only to Alpaca and never written anywhere. Only response
bodies are saved, never request headers. Keeps a few rows per response so the fixtures
stay small, and writes to tests/fixtures/alpaca/.
"""

import getpass
import json
from pathlib import Path

import httpx

OUT = Path(__file__).parent / "alpaca"
DATA = "https://data.alpaca.markets"
PAPER = "https://paper-api.alpaca.markets"
LIVE = "https://api.alpaca.markets"
KEEP_ASSETS = ("AAPL", "BRK.B", "SPY")


def main() -> None:
    key_id = getpass.getpass("Alpaca key id: ").strip()
    secret = getpass.getpass("Alpaca secret key: ").strip()
    key_type = input("Key type, paper or live [paper]: ").strip().lower() or "paper"
    headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}
    paper = PAPER if key_type != "live" else LIVE
    OUT.mkdir(exist_ok=True)
    bars = f"{DATA}/v2/stocks/AAPL/bars"
    common = {"feed": "sip", "adjustment": "raw"}
    with httpx.Client(timeout=30, headers=headers) as client:

        def save(name: str, data: object) -> None:
            text = json.dumps(data, indent=1)
            if key_id in text or secret in text:
                raise SystemExit(f"{name} echoes the key; not saved.")
            (OUT / name).write_text(text)

        def get(url: str, **params: object) -> dict | list:  # type: ignore[type-arg]
            resp = client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()  # type: ignore[no-any-return]

        page1 = get(
            bars, timeframe="30Min", start="2024-07-01T08:00:00Z", end="2024-07-01T20:30:00Z",
            limit=3, **common,
        )  # fmt: skip
        assert isinstance(page1, dict)
        save("bars_30m_page1.json", page1)
        page2 = get(
            bars, timeframe="30Min", start="2024-07-01T08:00:00Z", end="2024-07-01T20:30:00Z",
            limit=3, page_token=page1["next_page_token"], **common,
        )  # fmt: skip
        save("bars_30m_page2.json", page2)
        for name, tf in (("bars_1d.json", "1Day"), ("bars_1w.json", "1Week")):
            data = get(bars, timeframe=tf, start="2024-07-01T00:00:00Z", limit=2, **common)
            save(name, data)
        assets = get(f"{paper}/v2/assets", status="active", asset_class="us_equity")
        assert isinstance(assets, list)
        small = [a for a in assets if a["symbol"] in KEEP_ASSETS]
        save("assets_small.json", small)
        splits = get(
            f"{DATA}/v1/corporate-actions", symbols="NVDA", types="forward_split,reverse_split",
            start="2019-01-01", end="2024-12-31", limit=1,
        )  # fmt: skip
        save("splits_page1.json", splits)


if __name__ == "__main__":
    main()
