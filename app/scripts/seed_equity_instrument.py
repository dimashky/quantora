"""Dev-only (`make seed-dev`): add the demo equity instrument the import fixtures land on,
and (with `derive`) build its regular-hours 1h bars from the imported 30m ones.

The engine API adds instruments only from a provider's saved symbol list, and the equity list
comes from Alpaca, which needs a key; the harness runs with no secrets. So this adds one
clearly fictitious equity instrument straight into the harness data folder, while no engine
is running. Adding it again returns the existing one. Prints its id.

Its provider is `demo`, which the engine has no connection to: it is never offered for sync
(sync answers `sync.no_provider`, watchlist syncs skip it) and an Alpaca symbol refresh never
touches it. Equity read paths (sessions, split adjustment, import) key on asset class, time
zone and source, not on the provider.

`derive` runs after the seed has imported the DEMO 30m fixture and stopped its engine. The
engine derives equity 1h bars only after a provider sync, and DEMO has no provider, so this
calls the same derivation the sync uses (`derive_rth`) on DEMO's primary 30m dataset. The
result is a `derived:` 1h dataset, which the engine serves in regular hours only, so the
Asset screen's `bars.rth_only` path is reachable. Prints the bars written.

Run with the engine's venv and QUANTORA_DATA_DIR pointing at <repo>/.dev-data.
"""

import os
import sys
from pathlib import Path

from quantora_engine.core.errors import EngineError
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.data.derive import derive_rth
from quantora_engine.data.instruments import InstrumentRepo
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.store import duckdb as market_store
from quantora_engine.store import sqlite as app_store

# <repo>/.dev-data, from this file's place in <repo>/app/scripts/.
DEV_DATA = Path(__file__).resolve().parents[2] / ".dev-data"

DEMO = SymbolRef(
    provider="demo",
    provider_symbol="DEMO",
    symbol="DEMO",
    name="Demo equity (import fixture)",
    asset_class="equity",
    currency="USD",
    tz="America/New_York",
)


def main() -> None:
    root = os.environ.get(ENV_VAR, "")
    if not root or Path(root).expanduser().resolve() != DEV_DATA:
        sys.exit(f"Refusing to run: {ENV_VAR} must be the harness folder {DEV_DATA}.")
    args = sys.argv[1:]
    if args not in ([], ["derive"]):
        sys.exit("Usage: seed_equity_instrument.py [derive]")
    paths = DataPaths.from_root(DEV_DATA)
    paths.ensure()
    try:
        with_demo(paths, derive=args == ["derive"])
    except EngineError as err:
        hint = "Stop `make dev-web` first: one engine per data folder."
        sys.exit(f"seed-dev: {err.message} {hint}")


def with_demo(paths: DataPaths, *, derive: bool) -> None:
    """Add DEMO (or find it) and print its id; with `derive`, print the 1h bars derived."""
    app_db = app_store.AppDB.open(paths.app_db, app_store.DEFAULT_MIGRATIONS)
    try:
        market_db = market_store.MarketDB.open(
            paths.market_db, paths.tmp, market_store.DEFAULT_MIGRATIONS
        )
        try:
            demo_id = InstrumentRepo(market_db, app_db).add(DEMO).id
            if not derive:
                print(demo_id)
                return
            merged = derive_rth(market_db, demo_id, "1h", since_ms=None)
            print(f"{merged.inserted} new, {merged.updated} changed, {merged.unchanged} unchanged")
        finally:
            market_db.close()
    finally:
        app_db.close()


if __name__ == "__main__":
    main()
