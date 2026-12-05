"""Live Alpaca verification. Run it yourself in a terminal; tests never run it.

    cd engine && uv run python -m tests.live.alpaca_live_check

It asks for your Alpaca key id and secret (both hidden as you type) and the key type
(paper or live, default paper). The key is held in memory only: nothing is read from the
environment or arguments, and it is never written, printed or logged. The checks use a
temporary data folder that is deleted afterwards, never your real Quantora data.

Three checks (details in docs/DATA.md):
  1. SIP daily volume for AAPL on 2024-07-01 is within 1% of the consolidated volume.
  2. Alpaca reports AAPL's 4:1 split of 2020-08-31; the raw response shape is recorded.
  3. 1Day volume vs the sum of 1Min volume (regular session, and all sessions) for that day.

Writes tests/live/alpaca_live_results.json (no key in it; the write is refused if it would
contain the key id or secret). `uv run pytest -m live` then asserts on that file.
"""

import asyncio
import getpass
import json
import os
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.providers.alpaca import DATA_HOST, NY, AlpacaProvider
from quantora_engine.data.symbols import SymbolRef

RESULTS = Path(__file__).parent / "alpaca_live_results.json"

DAY = date(2024, 7, 1)  # a full regular session (the next day is the early-close one)
# Consolidated (all venues) AAPL volume for 2024-07-01, in shares. Source: Yahoo Finance daily
# history, https://finance.yahoo.com/quote/AAPL/history/ (read through its chart endpoint,
# https://query1.finance.yahoo.com/v8/finance/chart/AAPL?period1=1719792000&period2=1719964800&interval=1d,
# which returns volume 60402900 for the 2024-07-01 session).
CONSOLIDATED_VOLUME = 60_402_900
VOLUME_TOLERANCE = 0.01
SPLIT_EX_DATE = date(2020, 8, 31)
SPLIT_RATIO = 4.0

AAPL = SymbolRef(provider="alpaca", provider_symbol="AAPL", symbol="AAPL", asset_class="equity")


def _ny_ms(day: date, days: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=NY).timestamp() * 1000) + (
        days * 86_400_000
    )


def _shape(value: Any) -> Any:
    """The structure of a JSON value: keys and value types, none of the values."""
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    return type(value).__name__


async def _daily(provider: AlpacaProvider, tf: str, start: int, end: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    async for page in provider.fetch_bars(AAPL, tf, start, end):
        rows.extend(page.table.to_pylist())
    return rows


async def check_sip_volume(provider: AlpacaProvider) -> dict[str, Any]:
    start = _ny_ms(DAY)
    bars = await _daily(provider, "1D", start, start + 86_400_000)
    if len(bars) != 1:
        raise RuntimeError(f"expected one 1Day bar for {DAY}, got {len(bars)}")
    volume = bars[0]["volume"]
    error = abs(volume - CONSOLIDATED_VOLUME) / CONSOLIDATED_VOLUME
    return {
        "day": DAY.isoformat(),
        "alpaca_volume": volume,
        "consolidated_volume": CONSOLIDATED_VOLUME,
        "relative_error": round(error, 6),
        "passed": error <= VOLUME_TOLERANCE,
        "volume_scope": "consolidated" if error <= VOLUME_TOLERANCE else "single_venue",
    }


async def check_splits(provider: AlpacaProvider) -> dict[str, Any]:
    actions = await provider.fetch_corporate_actions(AAPL, date(2020, 1, 1), date(2020, 12, 31))
    raw = await provider._get(  # noqa: SLF001 - the raw body is the point of this check
        f"https://{DATA_HOST}/v1/corporate-actions",
        {
            "symbols": "AAPL",
            "types": "forward_split,reverse_split",
            "start": "2020-01-01",
            "end": "2020-12-31",
            "limit": 1000,
        },
    )
    found = [
        {"ex_date": a.ex_date.isoformat(), "ratio": a.ratio} for a in actions if a.kind == "split"
    ]
    return {
        "actions": found,
        "passed": any(
            a["ex_date"] == SPLIT_EX_DATE.isoformat() and a["ratio"] == SPLIT_RATIO for a in found
        ),
        "response_shape": _shape(raw),
        "response_sample": (raw.get("corporate_actions") or {}).get("forward_splits", [None])[:1],
    }


async def check_daily_ext_hours(provider: AlpacaProvider) -> dict[str, Any]:
    start = _ny_ms(DAY)
    end = _ny_ms(DAY, 1)
    daily = await _daily(provider, "1D", start, end)
    minutes = await _daily(provider, "1m", start, end)
    if len(daily) != 1 or not minutes:
        raise RuntimeError(f"got {len(daily)} daily bars and {len(minutes)} minute bars")
    volume = daily[0]["volume"]
    by_session: dict[str, float] = {}
    for bar in minutes:
        by_session[bar["session"]] = by_session.get(bar["session"], 0.0) + bar["volume"]
    regular = by_session.get("regular", 0.0)
    total = sum(by_session.values())
    to_regular = abs(volume - regular) / volume
    to_total = abs(volume - total) / volume
    if min(to_regular, to_total) > VOLUME_TOLERANCE:
        verdict = "inconclusive"
    else:
        verdict = "includes_extended_hours" if to_total < to_regular else "regular_only"
    return {
        "day": DAY.isoformat(),
        "daily_volume": volume,
        "minute_volume_by_session": by_session,
        "minute_volume_regular": regular,
        "minute_volume_all": total,
        "relative_gap_to_regular": round(to_regular, 6),
        "relative_gap_to_all": round(to_total, 6),
        "verdict": verdict,
        "passed": verdict != "inconclusive",
    }


CHECKS = {
    "sip_volume": check_sip_volume,
    "splits": check_splits,
    "daily_ext_hours": check_daily_ext_hours,
}


async def run_checks(ctx: EngineContext) -> dict[str, Any]:
    provider = ctx.providers["alpaca"]
    assert isinstance(provider, AlpacaProvider)
    results: dict[str, Any] = {}
    for name, check in CHECKS.items():
        try:
            results[name] = await check(provider)
        except (EngineError, RuntimeError) as exc:  # messages never carry the key
            results[name] = {"passed": False, "error": str(exc)}
    return results


def write_results(results: dict[str, Any], secrets: list[str], path: Path = RESULTS) -> None:
    """Write the results file, refusing if the text holds any of `secrets`."""
    text = json.dumps(results, indent=2, sort_keys=True)
    if any(s and s in text for s in secrets):
        raise SystemExit("The results contain your key, so nothing was written.")
    path.write_text(text + "\n")


async def amain(secrets: SecretStore) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="quantora-live-") as tmp:
        os.environ[ENV_VAR] = tmp
        ctx = EngineContext.create(DataPaths.from_env(), secrets)
        try:
            ctx.set_network_mode("sync")
            results = await run_checks(ctx)
        finally:
            await ctx.queue.shutdown(timeout_s=1)
            await ctx.gateway.aclose()
            ctx.bus.close()
            ctx.close()
        return results


def main() -> int:
    key_id = getpass.getpass("Alpaca key id: ").strip()
    secret = getpass.getpass("Alpaca secret key: ").strip()
    key_type = input("Key type, paper or live [paper]: ").strip().lower() or "paper"
    secrets = SecretStore()
    secrets.set("alpaca.key_id", key_id)
    secrets.set("alpaca.secret_key", secret)
    secrets.set("alpaca.key_type", key_type)
    checks = asyncio.run(amain(secrets))
    results = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "key_type": key_type,
        "checks": checks,
        "all_passed": all(c.get("passed") for c in checks.values()),
    }
    write_results(results, [key_id, secret])
    for name, check in checks.items():
        print(f"{'PASS' if check.get('passed') else 'FAIL'}  {name}", check.get("error", ""))
    sip = checks.get("sip_volume", {})
    if not sip.get("passed"):
        print("\nSIP volume is not within 1% of the consolidated figure. Report this: Alpaca")
        print("volume_scope should be changed to single_venue.")
    print(f"\nResults written to {RESULTS}")
    return 0 if results["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
