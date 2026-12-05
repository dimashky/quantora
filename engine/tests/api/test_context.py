"""EngineContext lifecycle: shutdown budget, robust stop, metrics events, profile changes."""

import asyncio
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from quantora_engine.context import EngineContext
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import SettingsPatch
from quantora_engine.data import importer
from quantora_engine.data.importer import ImportSpec
from quantora_engine.hardware.monitor import MetricsSample
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.tasks.model import TaskState
from quantora_engine.tasks.queue import TaskContext
from tests.api.seed import add_instrument

EST = ResourceEstimate(100, "io", "background")


async def test_stop_and_close_within_budget_despite_stubborn_handler(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    await ctx.start()

    async def stubborn(tc: TaskContext, params: dict[str, Any]) -> None:
        while True:  # never checkpoints, so never sees its cancel token
            await asyncio.sleep(0.01)

    ctx.queue.register("stubborn", stubborn)
    tid = ctx.queue.submit("stubborn", {}, "background", EST)
    async with asyncio.timeout(2):
        while ctx.queue.get(tid).state is not TaskState.RUNNING:
            await asyncio.sleep(0.01)

    started = time.monotonic()
    await ctx.stop()
    assert ctx.queue.get(tid).state is TaskState.INTERRUPTED
    ctx.close()
    assert time.monotonic() - started <= 4.0
    assert ctx.rm.snapshot()["used_mb"] == 0


async def test_stop_runs_every_step_even_if_one_fails(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    await ctx.start()
    q = ctx.bus.subscribe()

    def broken_stop() -> None:
        raise RuntimeError("monitor stop failed")

    ctx.monitor.stop = broken_stop  # type: ignore[method-assign]
    await ctx.stop()  # logs, does not raise
    assert q.get_nowait() is None  # the bus was still closed
    with pytest.raises(Exception, match="shutting down"):
        ctx.queue.submit("x", {}, "background", EST)  # the queue was still shut down
    ctx.close()


async def test_metrics_event_uses_epoch_ms(paths: DataPaths, fake_sample: MetricsSample) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    try:
        q = ctx.bus.subscribe()
        ctx._on_sample(fake_sample)
        event = q.get_nowait()
        assert event is not None and event["type"] == "system.metrics"
        assert event["data"]["t"] == 1_700_000_000_000
        assert isinstance(event["data"]["t"], int)
        assert event["data"]["resources"]["used_mb"] == 0
    finally:
        ctx.bus.close()
        ctx.close()


async def test_concurrent_profile_changes_keep_duckdb_in_step(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    applied: list[int] = []
    original = ctx.market_db.apply_limits

    def slow_for_performance(memory_mb: int, threads: int) -> None:
        if memory_mb == 3072:
            time.sleep(0.2)  # the first change finishes last without serialization
        original(memory_mb, threads)
        applied.append(memory_mb)

    ctx.market_db.apply_limits = slow_for_performance  # type: ignore[method-assign]
    try:
        await asyncio.gather(ctx.apply_profile("performance"), ctx.apply_profile("economy"))
        assert ctx.rm.profile.name == "economy"
        assert applied[-1] == ctx.rm.profile.duckdb_memory_mb
    finally:
        ctx.close()


# -- shutdown with DuckDB work running in worker threads ----------------------------------

SLOW_SQL = "SELECT count(*) FROM range(100000000000) a"  # minutes unless interrupted


async def _wait_for_query(ctx: EngineContext) -> None:
    async with asyncio.timeout(10):
        while not ctx.market_db._active:
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)  # well inside the query


async def test_stop_interrupts_a_thread_bound_duckdb_query(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    await ctx.start()

    def slow_query() -> None:
        with ctx.market_db.cursor() as cur:
            cur.execute(SLOW_SQL)

    async def busy(tc: TaskContext, params: dict[str, Any]) -> None:
        await asyncio.to_thread(slow_query)  # no checkpoint until DuckDB returns

    ctx.queue.register("busy", busy)
    tid = ctx.queue.submit("busy", {}, "background", EST)
    await _wait_for_query(ctx)

    started = time.monotonic()
    await ctx.stop()
    state = ctx.queue.get(tid).state
    ctx.close()
    assert time.monotonic() - started <= 4.0 - 1.0  # 1 s is the HTTP drain, not here
    assert state is TaskState.INTERRUPTED
    assert ctx.market_db._active == 0  # the query was interrupted, not left running


async def test_stop_interrupts_import_staging(
    paths: DataPaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    await ctx.start()
    iid = add_instrument(ctx, "AAPL")
    csv = tmp_path / "big.csv"
    csv.write_text("time,open,high,low,close\n2024-01-02,1,2,0.5,1.5\n")
    real_stage_sql = importer._stage_sql

    def slow_stage_sql(stg: str, spec: ImportSpec, dtypes: dict[str, str]) -> str:
        sql = real_stage_sql(stg, spec, dtypes)  # a whole-file read that takes minutes
        return sql.replace("WHERE ts IS NOT NULL", f"WHERE ({SLOW_SQL}) > 0 AND ts IS NOT NULL")

    monkeypatch.setattr(importer, "_stage_sql", slow_stage_sql)
    spec = {"path": str(csv), "instrument_id": iid, "tf": "1D",
            "mapping": {"ts": "time", "open": "open", "high": "high", "low": "low",
                        "close": "close"}}  # fmt: skip
    tid = ctx.queue.submit(importer.IMPORT_TASK, spec, "interactive", EST)
    await _wait_for_query(ctx)

    started = time.monotonic()
    await ctx.stop()
    state = ctx.queue.get(tid).state
    ctx.close()
    assert time.monotonic() - started <= 4.0 - 1.0
    assert state is TaskState.INTERRUPTED
    assert ctx.market_db._active == 0


# -- audit retention and secret changes ---------------------------------------------------


def _audit_rows(ctx: EngineContext) -> list[dict[str, Any]]:
    return [dict(r) for r in ctx.app_db.execute("SELECT * FROM audit_log ORDER BY id")]


async def test_start_prunes_the_audit_log(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    old = (datetime.now(UTC) - timedelta(days=200)).isoformat()
    ctx.app_db.execute("INSERT INTO audit_log (ts, kind, action) VALUES (?, 'k', 'old')", (old,))
    ctx.app_db.audit("k", "recent")
    await ctx.start()
    try:
        assert [r["action"] for r in _audit_rows(ctx)] == ["recent"]  # 180 days by default
    finally:
        await ctx.stop()
        ctx.close()


async def test_prune_failure_at_start_is_logged_and_the_engine_still_starts(
    paths: DataPaths,
    engine_log: Callable[[Callable[[], list[str]]], Callable[[], str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_log = engine_log(lambda: [])
    ctx = EngineContext.create(paths, SecretStore())

    def broken(older_than_days: int) -> int:
        raise sqlite3.OperationalError("database disk image is malformed")

    monkeypatch.setattr(ctx.queue, "prune_finished", broken)
    try:
        await ctx.start()  # does not raise: a crash here would become a restart loop
        assert ctx.monitor._task is not None  # start ran to its end
        log = read_log()
        assert "Pruning finished tasks failed" in log
        assert "database disk image is malformed" in log  # the traceback is kept
    finally:
        await ctx.stop()
        ctx.close()


def test_shorter_retention_prunes_right_away(ctx: EngineContext) -> None:
    ten_days = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    ctx.app_db.execute(
        "INSERT INTO audit_log (ts, kind, action) VALUES (?, 'k', 'ten_days')", (ten_days,)
    )
    ctx.update_settings(SettingsPatch(audit_retention_days=30))
    assert "ten_days" in [r["action"] for r in _audit_rows(ctx)]
    ctx.update_settings(SettingsPatch(audit_retention_days=7))
    actions = [r["action"] for r in _audit_rows(ctx)]
    assert "ten_days" not in actions
    assert actions[-1] == "update"  # the settings change itself is kept


def test_secret_changes_are_audited_by_name_only(ctx: EngineContext) -> None:
    value = "SKsecretVALUE-0123456789"
    ctx.record_secret_change("alpaca.secret_key", removed=False)
    ctx.record_secret_change("alpaca.secret_key", removed=True)
    rows = [r for r in _audit_rows(ctx) if r["kind"] == "secrets"]
    assert [(r["action"], r["target"], r["detail"]) for r in rows] == [
        ("updated", "alpaca.secret_key", None),
        ("removed", "alpaca.secret_key", None),
    ]
    assert value not in str(_audit_rows(ctx))


def test_secret_change_after_close_does_not_raise(ctx: EngineContext) -> None:
    ctx.close()
    ctx.record_secret_change("alpaca.secret_key", removed=True)  # logged, not raised


# -- unreadable stored settings -----------------------------------------------------------


def test_corrupt_settings_row_falls_back_to_its_default(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    ctx.update_settings(SettingsPatch(theme="daylight", audit_retention_days=30))
    ctx.app_db.execute("UPDATE settings SET value = '{not json' WHERE key = 'audit_retention_days'")
    ctx.close()
    again = EngineContext.create(paths, SecretStore())
    try:
        assert again.settings_cache.audit_retention_days == 180  # the default
        assert again.settings_cache.theme == "daylight"  # the readable rows still load
    finally:
        again.close()
