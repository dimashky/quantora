"""Weights and a temporary crypto window for the real Kronos tests."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.install import matching, weight_path
from quantora_engine.models.registry import environment_ready
from tests.api.seed import add_instrument

_MODEL_REPO = "NeoQuasar/Kronos-base"
_TOKENIZER_REPO = "NeoQuasar/Kronos-Tokenizer-base"
_FILES = ("config.json", "model.safetensors")
_HOUR_MS = 3_600_000
_BARS = 128


def _hubs() -> list[tuple[str, Path]]:
    """Search `QUANTORA_HF_CACHE` when it is set, otherwise the usual hub dirs."""
    raw = os.environ.get("QUANTORA_HF_CACHE")
    if raw is not None:
        return [("QUANTORA_HF_CACHE", Path(raw).expanduser())]
    hubs: list[tuple[str, Path]] = []
    home = os.environ.get("HF_HOME")
    if home:
        hubs.append(("HF_HOME", Path(home).expanduser() / "hub"))
    hubs.append(("HF_HOME", Path.home() / ".cache" / "huggingface" / "hub"))
    return hubs


def _snapshot(hub: Path, repo: str, revision: str) -> Path:
    return hub / f"models--{repo.replace('/', '--')}" / "snapshots" / revision


def _revision(repo: str) -> str:
    spec = CATALOG["kronos-base"]
    return next(item.revision for item in spec.weights if item.repo_id == repo)


def _complete(directory: Path) -> bool:
    return all((directory / name).is_file() for name in _FILES)


def _locate() -> tuple[Path, Path] | str:
    hubs = _hubs()
    checked = [f"{name}={hub}" for name, hub in hubs]
    model_rev = _revision(_MODEL_REPO)
    token_rev = _revision(_TOKENIZER_REPO)
    for _name, hub in hubs:
        model = _snapshot(hub, _MODEL_REPO, model_rev)
        tokenizer = _snapshot(hub, _TOKENIZER_REPO, token_rev)
        if _complete(model) and _complete(tokenizer):
            return model, tokenizer
    looked = ", ".join(checked) if checked else "no hub directory"
    return (
        "Pinned Kronos snapshots were not found "
        f"({looked}). Set QUANTORA_HF_CACHE to the hub directory that holds "
        "models--NeoQuasar--Kronos-base and models--NeoQuasar--Kronos-Tokenizer-base."
    )


@pytest.fixture(scope="session")
def kronos_weights() -> tuple[Path, Path]:
    """Snapshot directories, or a skip that names the cache variable."""
    found = _locate()
    if isinstance(found, str):
        pytest.skip(found)
    if not environment_ready("kronos"):
        pytest.skip(
            "The Kronos environment is not set up. "
            "Run `make setup-models` in a terminal, then load again."
        )
    return found


def _seed_bars(ctx: EngineContext) -> int:
    """128 seeded random-walk hourly bars on a crypto Binance dataset."""
    rng = np.random.default_rng(7)
    steps = rng.normal(0.0, 0.01, size=_BARS)
    close = 100.0 * np.exp(np.cumsum(steps))
    open_ = np.empty(_BARS, dtype=np.float64)
    open_[0] = 100.0
    open_[1:] = close[:-1]
    wick = np.abs(rng.normal(0.0, 0.002, size=_BARS))
    high = np.maximum(open_, close) * (1.0 + wick)
    low = np.minimum(open_, close) * (1.0 - wick)
    volume = rng.uniform(100.0, 1000.0, size=_BARS)
    t0 = (1_700_000_000_000 // _HOUR_MS) * _HOUR_MS
    ts = [t0 + index * _HOUR_MS for index in range(_BARS)]
    instrument_id = add_instrument(ctx, "BTCUSDT", "crypto")
    merge_bars(
        ctx.market_db,
        instrument_id,
        "1h",
        "binance",
        pa.table(
            {
                "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "session": ["na"] * _BARS,
            }
        ),
    )
    ctx.coverage.upsert_from_bars(
        instrument_id,
        "1h",
        "binance",
        volume_scope="single_venue",
        turnover_kind="none",
    )
    return instrument_id


def _link_weights(ctx: EngineContext, model_dir: Path, tokenizer_dir: Path) -> None:
    spec = CATALOG["kronos-base"]
    roots = {_MODEL_REPO: model_dir, _TOKENIZER_REPO: tokenizer_dir}
    for weight in spec.weights:
        dest = weight_path(ctx.paths.models, spec, weight)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(roots[weight.repo_id].joinpath(weight.path).resolve())
        if not matching(dest, weight):
            pytest.fail(f"pinned file does not match through the symlink: {dest}")


@pytest.fixture
async def kronos_ctx(
    ctx: EngineContext, kronos_weights: tuple[Path, Path]
) -> AsyncIterator[tuple[EngineContext, int]]:
    """`ctx` with the four pinned files linked and a 128-bar crypto 1h window.

    Balanced keeps the worker resident after a run (idle unload is 120 s).
    """
    model_dir, tokenizer_dir = kronos_weights
    _link_weights(ctx, model_dir, tokenizer_dir)
    instrument_id = _seed_bars(ctx)
    await ctx.apply_profile("balanced")
    try:
        yield ctx, instrument_id
    finally:
        try:
            await ctx.models.unload("kronos-base", force=True)
        except Exception:
            ctx.models.kill_all()
            await ctx.models.reap_all()
