"""Sync: incremental, resumable, memory-bounded provider sync; symbol refresh; the sync API."""

import asyncio
import threading
import time as clock
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime, time
from typing import Any

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from quantora_engine import context
from quantora_engine.api.app import create_app
from quantora_engine.api.events import Event
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import ProviderError
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import SettingsPatch
from quantora_engine.data import sync
from quantora_engine.data.bars import BAR_SCHEMA, read_bars
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.coverage import Coverage
from quantora_engine.data.providers.base import TF_MS, BarPage, Capabilities, CorporateAction
from quantora_engine.data.symbols import SymbolRef, SymbolUniverse
from quantora_engine.resources.manager import HALVED_NOTE
from quantora_engine.resources.pressure import PressureState
from quantora_engine.tasks.model import TaskRecord, TaskState
from tests.conftest import PORT, TOKEN

MIN = 60_000
DAY = 86_400_000
T0 = 1_704_067_200_000  # 2024-01-01 00:00 UTC
NETWORK_DOWN = ("provider.network_error", "The connection to binance failed.",
                "Check your internet connection and try again.")  # fmt: skip
_DONE = ("completed", "failed", "cancelled", "interrupted")
NOW = T0 + 25 * MIN  # the sync clock: just after crypto_fake's last 1m bar
_clock = [NOW]


def set_now(ms: int) -> None:
    """Move the sync clock (a sync fetches up to now)."""
    _clock[0] = ms


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    _clock[0] = NOW
    monkeypatch.setattr(sync, "_now_ms", lambda: _clock[0])


PageHook = Callable[[SymbolRef, int], Awaitable[None]]


def rows(start: int, n: int, step: int, session: str = "na") -> list[dict[str, Any]]:
    return [
        {"ts": start + i * step, "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i,
         "close": 100.5 + i, "volume": 10.0 + i, "turnover": 1000.0 + i, "session": session}
        for i in range(n)
    ]  # fmt: skip


def to_table(chunk: list[dict[str, Any]]) -> pa.Table:
    cols = {f.name: [r.get(f.name) for r in chunk] for f in BAR_SCHEMA}
    cols["ts"] = pa.array(cols["ts"], pa.int64()).cast(pa.timestamp("ms", tz="UTC"))
    return pa.table(cols, schema=BAR_SCHEMA)


class FakeProvider:
    """Serves the bars of a list, in pages of at most `max_page` rows (and `page_limit`)."""

    def __init__(
        self,
        id_: str,
        asset_classes: tuple[Any, ...],
        bars: dict[str, list[dict[str, Any]]],
        *,
        max_page: int = 10,
        earliest: date = date(2024, 1, 1),
    ) -> None:
        self.id = id_
        self.asset_classes = asset_classes
        self.bars = bars
        self.max_page = max_page
        self.earliest = earliest
        self.calls: list[tuple[str, int, int | None]] = []  # (tf, start_ms, page_limit)
        self.served: list[int] = []  # rows in each page served
        self.before_page: PageHook | None = None  # (ref, page number within the call)
        self.splits: list[CorporateAction] = []
        self.splits_error: ProviderError | None = None
        self.action_calls = 0
        self.symbols: list[SymbolRef] = []

    def capabilities(self) -> Capabilities:
        return Capabilities(
            timeframes=tuple(TF_MS),
            asset_classes=self.asset_classes,
            earliest=self.earliest,
            volume_scope="single_venue" if self.id == "binance" else "consolidated",
            has_turnover=self.id == "binance",
            delay_ms=0,
        )

    async def list_symbols(self) -> list[SymbolRef]:
        return list(self.symbols)

    async def fetch_bars(
        self, ref: SymbolRef, tf: str, start_ms: int, end_ms: int, *, page_limit: int | None = None
    ) -> AsyncIterator[BarPage]:
        self.calls.append((tf, start_ms, page_limit))
        limit = min(self.max_page, page_limit or self.max_page)
        wanted = [r for r in self.bars.get(tf, []) if start_ms <= r["ts"] < end_ms]
        for n, i in enumerate(range(0, len(wanted), limit)):
            if self.before_page is not None:
                await self.before_page(ref, n)
            chunk = wanted[i : i + limit]
            self.served.append(len(chunk))
            more = i + limit < len(wanted)
            yield BarPage(to_table(chunk), chunk[-1]["ts"] + TF_MS[tf] if more else None)

    async def fetch_corporate_actions(
        self, ref: SymbolRef, start: date, end: date
    ) -> list[CorporateAction]:
        self.action_calls += 1
        if self.splits_error is not None:
            raise self.splits_error
        return [a for a in self.splits if start <= a.ex_date <= end]


def crypto_fake(ctx: EngineContext, n: int = 25) -> FakeProvider:
    fake = FakeProvider("binance", ("crypto",), {"1m": rows(T0, n, MIN)})
    ctx.providers["binance"] = fake  # type: ignore[assignment]
    return fake


def add(ctx: EngineContext, provider: str, symbol: str, asset_class: str = "crypto") -> int:
    ref = SymbolRef.model_validate(
        {"provider": provider, "provider_symbol": symbol, "symbol": symbol,
         "asset_class": asset_class}
    )  # fmt: skip
    return ctx.instruments.add(ref).id


def ny_ms(day: date, hh: int, mm: int) -> int:
    return int(datetime.combine(day, time(hh, mm), tzinfo=NY).timestamp() * 1000)


def bars_of(ctx: EngineContext, iid: int, tf: str, source: str) -> list[dict[str, Any]]:
    return read_bars(ctx.market_db, iid, tf, source).to_pylist()


def cov(ctx: EngineContext, iid: int, tf: str, source: str) -> Coverage:
    return next(c for c in ctx.coverage.get(iid) if (c.timeframe, c.source) == (tf, source))


def drain(q: "asyncio.Queue[Event | None]", type_: str) -> list[dict[str, Any]]:
    out = []
    while not q.empty():
        event = q.get_nowait()
        if event is not None and event["type"] == type_:
            out.append(event["data"])
    return out


@pytest.fixture
async def eng(ctx: EngineContext) -> AsyncIterator[EngineContext]:
    ctx.set_network_mode("sync")
    yield ctx
    await ctx.queue.shutdown(timeout_s=1)
    await ctx.gateway.aclose()
    ctx.bus.close()


async def finished(ctx: EngineContext, task_id: str) -> TaskRecord:
    async with asyncio.timeout(20):
        while (rec := ctx.queue.get(task_id)).state not in _DONE:
            await asyncio.sleep(0.01)
    return rec


async def run_sync(ctx: EngineContext, iid: int, tf: str, **kw: Any) -> TaskRecord:
    (task_id,) = sync.submit_syncs(ctx, [(iid, tf)], **kw)
    return await finished(ctx, task_id)


# -- the sync task ------------------------------------------------------------


async def test_sync_full_then_incremental(eng: EngineContext) -> None:
    fake = crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    batch = eng.rm.profile.batch_rows
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed", rec.error
    assert fake.calls == [("1m", T0, batch)]  # first sync: from the provider's earliest date
    assert fake.served == [10, 10, 5]
    assert rec.result is not None and rec.result["inserted"] == 25
    c = cov(eng, iid, "1m", "binance")
    assert (c.bar_count, c.start_ts, c.end_ts) == (25, T0, T0 + 24 * MIN)
    assert (c.volume_scope, c.turnover_kind, c.is_primary) == ("single_venue", "measured", True)
    assert c.last_synced_at is not None and c.last_error is None

    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed", rec.error
    assert fake.calls[-1][1] == T0 + 22 * MIN  # only the overlap: the last 3 bars
    assert fake.served[3:] == [3]
    assert rec.result is not None
    assert (rec.result["inserted"], rec.result["unchanged"]) == (0, 3)
    assert cov(eng, iid, "1m", "binance").bar_count == 25


async def test_interrupt_resume_equals_uninterrupted(eng: EngineContext) -> None:
    fake = crypto_fake(eng)
    dropped: list[int] = []

    async def drop(ref: SymbolRef, page: int) -> None:
        if ref.symbol == "X" and page == 2 and not dropped:
            dropped.append(page)
            raise ProviderError(*NETWORK_DOWN)

    fake.before_page = drop
    x, y = add(eng, "binance", "X"), add(eng, "binance", "Y")
    (task_id,) = sync.submit_syncs(eng, [(x, "1m")])
    rec = await finished(eng, task_id)
    assert rec.state == "interrupted" and rec.error is None
    assert any("Check your internet connection" in note for note in rec.notes)
    assert len(bars_of(eng, x, "1m", "binance")) == 20

    eng.queue.resume(task_id)
    rec = await finished(eng, task_id)
    assert rec.state == "completed", rec.error
    assert fake.calls[-1][1] == T0 + 20 * MIN  # continued from the checkpoint
    assert (await run_sync(eng, y, "1m")).state == "completed"
    resumed, clean = bars_of(eng, x, "1m", "binance"), bars_of(eng, y, "1m", "binance")
    assert resumed == clean and len(clean) == 25
    with eng.market_db.cursor() as cur:
        row = cur.execute(
            "SELECT count(*), count(DISTINCT ts) FROM bars WHERE instrument_id = ?", [x]
        ).fetchone()
    assert row == (25, 25)


async def test_offline_switch_mid_sync(eng: EngineContext) -> None:
    fake = crypto_fake(eng)
    reached = asyncio.Event()

    async def rate_limited(ref: SymbolRef, page: int) -> None:
        if page == 2:
            reached.set()
            await eng.gateway.sleep(30)  # a rate-limit wait: going offline aborts it

    fake.before_page = rate_limited
    iid = add(eng, "binance", "BTCUSDT")
    (task_id,) = sync.submit_syncs(eng, [(iid, "1m")])
    async with asyncio.timeout(10):
        await reached.wait()
    eng.set_network_mode("offline")
    rec = await finished(eng, task_id)
    assert rec.state == "interrupted"
    assert sync.OFFLINE_NOTE in rec.notes
    assert fake.served == [10, 10] and len(bars_of(eng, iid, "1m", "binance")) == 20

    fake.before_page = None
    eng.queue.resume(task_id)  # still offline: stops again before fetching anything
    rec = await finished(eng, task_id)
    assert rec.state == "interrupted" and len(fake.calls) == 1

    eng.set_network_mode("sync")
    eng.queue.resume(task_id)
    rec = await finished(eng, task_id)
    assert rec.state == "completed", rec.error
    assert fake.calls[-1][1] == T0 + 20 * MIN
    assert len(bars_of(eng, iid, "1m", "binance")) == 25


async def test_mode_switch_between_pages_stops_within_one_page(eng: EngineContext) -> None:
    fake = crypto_fake(eng)

    async def switch(ref: SymbolRef, page: int) -> None:
        if page == 1:
            eng.set_network_mode("offline")  # the page in hand is still stored

    fake.before_page = switch
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "interrupted" and sync.OFFLINE_NOTE in rec.notes
    assert fake.served == [10, 10] and len(bars_of(eng, iid, "1m", "binance")) == 20


def _equity_30m(days: list[date]) -> list[dict[str, Any]]:
    cal = SessionCalendar.get()
    out: list[dict[str, Any]] = []
    for day in days:
        opens = cal.expected_bar_opens("30m", ny_ms(day, 9, 30), ny_ms(day, 16, 0) - 1, "regular")
        out += [
            r | {"ts": int(t)}
            for r, t in zip(rows(0, len(opens), 1, "regular"), opens, strict=True)
        ]
    return out


async def test_equity_1h_derives(eng: EngineContext) -> None:
    days = [date(2024, 7, 1), date(2024, 7, 2)]
    set_now(ny_ms(date(2024, 7, 3), 0, 0))
    bars = await asyncio.to_thread(_equity_30m, days)
    fake = FakeProvider("alpaca", ("equity", "etf"), {"30m": bars}, earliest=days[0])
    fake.splits = [CorporateAction(date(2024, 7, 2), "split", 4.0, None)]
    eng.providers["alpaca"] = fake  # type: ignore[assignment]
    iid = add(eng, "alpaca", "AAPL", "equity")
    events = eng.bus.subscribe()

    rec = await run_sync(eng, iid, "1h", start_ms=ny_ms(days[0], 0, 0))
    assert rec.state == "completed", rec.error
    assert {c[0] for c in fake.calls} == {"30m"}  # 1h is never fetched for equities
    assert fake.calls[0][1] == ny_ms(days[0], 0, 0)
    assert len(bars_of(eng, iid, "30m", "alpaca")) == 26
    derived = bars_of(eng, iid, "1h", "derived:alpaca-30m")
    assert len(derived) == 14
    assert {(c.timeframe, c.source) for c in eng.coverage.get(iid)} == {
        ("30m", "alpaca"),
        ("1h", "derived:alpaca-30m"),
    }
    updated = drain(events, "data.updated")
    assert {(e["tf"], e["source"]) for e in updated} == {
        ("30m", "alpaca"),
        ("1h", "derived:alpaca-30m"),
    }
    by_source = {e["source"]: e for e in updated}
    assert by_source["alpaca"]["start_ts"] == bars[0]["ts"]
    assert by_source["alpaca"]["end_ts"] == bars[-1]["ts"]
    assert by_source["derived:alpaca-30m"]["start_ts"] <= derived[0]["ts"].timestamp() * 1000

    await run_sync(eng, iid, "1h")  # a second run: splits fetched again, stored once
    assert fake.action_calls == 2
    with eng.market_db.cursor() as cur:
        actions = cur.execute(
            "SELECT instrument_id, ex_date, kind, ratio, cash, source FROM corporate_actions"
        ).fetchall()
    assert actions == [(iid, date(2024, 7, 2), "split", 4.0, None, "alpaca")]


async def test_derive_covers_30m_synced_before(eng: EngineContext) -> None:
    """1h after a 30m-only sync, and after 30m moved on by several days: no 1h gaps."""
    first, later = [date(2024, 7, 1), date(2024, 7, 2)], [date(2024, 7, 5), date(2024, 7, 8)]
    set_now(ny_ms(date(2024, 7, 9), 0, 0))
    fake = FakeProvider("alpaca", ("equity", "etf"), {"30m": []}, earliest=first[0])
    fake.bars["30m"] = await asyncio.to_thread(_equity_30m, first)
    eng.providers["alpaca"] = fake  # type: ignore[assignment]
    iid = add(eng, "alpaca", "AAPL", "equity")
    assert (await run_sync(eng, iid, "30m")).state == "completed"
    assert (await run_sync(eng, iid, "1h")).state == "completed"
    assert len(bars_of(eng, iid, "1h", "derived:alpaca-30m")) == 14  # both days

    fake.bars["30m"] = await asyncio.to_thread(_equity_30m, first + later)
    assert (await run_sync(eng, iid, "30m")).state == "completed"  # 30m runs ahead
    assert (await run_sync(eng, iid, "1h")).state == "completed"
    derived = bars_of(eng, iid, "1h", "derived:alpaca-30m")
    days = sorted({row["ts"].astimezone(NY).date() for row in derived})
    assert days == first + later and len(derived) == 28


async def test_splits_unavailable_is_noted_and_sync_continues(eng: EngineContext) -> None:
    set_now(ny_ms(date(2024, 7, 2), 0, 0))
    bars = await asyncio.to_thread(_equity_30m, [date(2024, 7, 1)])
    fake = FakeProvider("alpaca", ("equity", "etf"), {"30m": bars}, earliest=date(2024, 7, 1))
    fake.splits_error = ProviderError(
        "provider.splits_unavailable", "Alpaca doesn't offer split data on this account."
    )
    eng.providers["alpaca"] = fake  # type: ignore[assignment]
    iid = add(eng, "alpaca", "AAPL", "equity")
    rec = await run_sync(eng, iid, "30m")
    assert rec.state == "completed", rec.error
    assert cov(eng, iid, "30m", "alpaca").notes == "splits_unavailable"
    assert len(bars_of(eng, iid, "30m", "alpaca")) == 13


async def test_revision_logged(eng: EngineContext) -> None:
    fake = crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    assert (await run_sync(eng, iid, "1m")).state == "completed"
    fake.bars["1m"][-1]["close"] += 0.25  # the provider revises its newest bar
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed" and rec.result is not None
    assert rec.result["revised"] == 1
    with eng.market_db.cursor() as cur:
        revised = cur.execute(
            "SELECT epoch_ms(ts_start), source FROM data_issues WHERE kind = 'revised'"
        ).fetchall()
    assert revised == [(T0 + 24 * MIN, "binance")]
    assert bars_of(eng, iid, "1m", "binance")[-1]["close"] == 100.5 + 24 + 0.25


async def test_publishes_data_updated(eng: EngineContext) -> None:
    crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    events = eng.bus.subscribe()
    assert (await run_sync(eng, iid, "1m")).state == "completed"
    assert drain(events, "data.updated") == [
        {"instrument_id": iid, "tf": "1m", "source": "binance",
         "start_ts": T0, "end_ts": T0 + 24 * MIN}
    ]  # fmt: skip
    assert (await run_sync(eng, iid, "1m")).state == "completed"
    assert drain(events, "data.updated") == []  # overlap only, nothing changed: no event


async def test_unchanged_equity_rerun_publishes_nothing(eng: EngineContext) -> None:
    set_now(ny_ms(date(2024, 7, 2), 0, 0))
    bars = await asyncio.to_thread(_equity_30m, [date(2024, 7, 1)])
    fake = FakeProvider("alpaca", ("equity", "etf"), {"30m": bars}, earliest=date(2024, 7, 1))
    eng.providers["alpaca"] = fake  # type: ignore[assignment]
    iid = add(eng, "alpaca", "AAPL", "equity")
    assert (await run_sync(eng, iid, "1h")).state == "completed"
    events = eng.bus.subscribe()
    assert (await run_sync(eng, iid, "1h")).state == "completed"
    assert drain(events, "data.updated") == []


async def test_permanent_error_fails_and_records_last_error(eng: EngineContext) -> None:
    fake = crypto_fake(eng)

    async def garbled(ref: SymbolRef, page: int) -> None:
        if page == 1:
            raise ProviderError(
                "provider.bad_response", "Binance sent data Quantora couldn't read.", "Later."
            )

    fake.before_page = garbled
    iid = add(eng, "binance", "BTCUSDT")
    events = eng.bus.subscribe()
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "failed"
    assert rec.error is not None and rec.error.code == "provider.bad_response"
    c = cov(eng, iid, "1m", "binance")
    assert c.last_error == "Binance sent data Quantora couldn't read."
    assert c.bar_count == 10
    # The page stored before the failure is announced, so the chart isn't left stale.
    assert drain(events, "data.updated") == [
        {"instrument_id": iid, "tf": "1m", "source": "binance",
         "start_ts": T0, "end_ts": T0 + 9 * MIN}
    ]  # fmt: skip


async def test_failure_after_all_pages_still_publishes(eng: EngineContext) -> None:
    set_now(ny_ms(date(2024, 7, 2), 0, 0))
    bars = await asyncio.to_thread(_equity_30m, [date(2024, 7, 1)])
    fake = FakeProvider("alpaca", ("equity", "etf"), {"30m": bars}, earliest=date(2024, 7, 1))
    fake.splits_error = ProviderError("provider.rejected", "Alpaca rejected the request.")
    eng.providers["alpaca"] = fake  # type: ignore[assignment]
    iid = add(eng, "alpaca", "AAPL", "equity")
    events = eng.bus.subscribe()
    rec = await run_sync(eng, iid, "30m")
    assert rec.state == "failed" and rec.error is not None
    assert rec.error.code == "provider.rejected"
    assert drain(events, "data.updated") == [
        {"instrument_id": iid, "tf": "30m", "source": "alpaca",
         "start_ts": bars[0]["ts"], "end_ts": bars[-1]["ts"]}
    ]  # fmt: skip


async def test_failure_before_any_bar_leaves_no_coverage(eng: EngineContext) -> None:
    fake = crypto_fake(eng)

    async def no_key(ref: SymbolRef, page: int) -> None:
        raise ProviderError("provider.missing_credentials", "Quantora needs your key.")

    fake.before_page = no_key
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "failed" and rec.error is not None
    assert rec.error.code == "provider.missing_credentials"
    assert eng.coverage.get(iid) == []


async def test_page_size_follows_lease(eng: EngineContext) -> None:
    fake = crypto_fake(eng)

    async def squeeze(ref: SymbolRef, page: int) -> None:
        if page == 1:
            eng.rm.on_pressure(PressureState.ELEVATED)

    fake.before_page = squeeze
    iid = add(eng, "binance", "BTCUSDT")
    batch = eng.rm.profile.batch_rows
    try:
        rec = await run_sync(eng, iid, "1m")
    finally:
        eng.rm.on_pressure(PressureState.NORMAL)
    assert rec.state == "completed", rec.error
    assert [(c[1], c[2]) for c in fake.calls] == [(T0, batch), (T0 + 20 * MIN, batch // 2)]
    assert HALVED_NOTE in rec.notes
    assert len(bars_of(eng, iid, "1m", "binance")) == 25


async def test_active_sync_is_reused(eng: EngineContext) -> None:
    fake = crypto_fake(eng)
    gate = asyncio.Event()

    async def hold(ref: SymbolRef, page: int) -> None:
        await gate.wait()

    fake.before_page = hold
    iid = add(eng, "binance", "BTCUSDT")
    a, again, other = sync.submit_syncs(eng, [(iid, "1m"), (iid, "1m"), (iid, "5m")])
    assert a == again != other
    assert sync.submit_syncs(eng, [(iid, "1m")]) == [a]
    eng.queue.pause(a)
    gate.set()
    async with asyncio.timeout(10):
        while eng.queue.get(a).state != "paused":
            await asyncio.sleep(0.01)
    assert sync.submit_syncs(eng, [(iid, "1m")]) == [a]  # paused still counts as active
    eng.queue.resume(a)
    assert (await finished(eng, a)).state == "completed"
    assert (await finished(eng, other)).state == "completed"
    assert sync.submit_syncs(eng, [(iid, "1m")]) != [a]  # finished: a new sync
    await finished(eng, sync.submit_syncs(eng, [(iid, "1m")])[0])


async def test_follow_sync_keeps_one_finished_row_per_dataset(eng: EngineContext) -> None:
    crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    manual = await run_sync(eng, iid, "1m")
    other = await run_sync(eng, iid, "5m", follow=True)
    first = await run_sync(eng, iid, "1m", follow=True)
    assert first.params["follow"] is True
    second = await run_sync(eng, iid, "1m", follow=True)
    assert second.state == "completed", second.error
    ids = {r.id for r in eng.queue.list() if r.type == sync.SYNC_TASK}
    # The earlier follow row of 1m is gone; the manual sync and the 5m follow row stay.
    assert ids == {manual.id, other.id, second.id}


async def test_equity_follow_acknowledges_empty_minutes_after_the_final_trade(
    eng: EngineContext,
) -> None:
    friday = date(2026, 12, 11)
    first_trade = ny_ms(friday, 19, 42)
    fake = FakeProvider("alpaca", ("equity",), {"1m": rows(first_trade, 1, MIN, "post")})
    eng.providers["alpaca"] = fake  # type: ignore[assignment]
    iid = add(eng, "alpaca", "THIN", "equity")
    set_now(ny_ms(friday, 19, 43))
    assert (await run_sync(eng, iid, "1m", start_ms=first_trade)).state == "completed"
    calls = len(fake.calls)

    set_now(ny_ms(friday, 20, 0))
    assert (await run_sync(eng, iid, "1m", follow=True)).state == "completed"
    assert len(fake.calls) == calls + 1
    set_now(ny_ms(friday, 21, 0))
    assert (await run_sync(eng, iid, "1m", follow=True)).state == "completed"
    assert len(fake.calls) == calls + 1


def test_sync_route_passes_follow(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    assert client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth).is_success
    crypto_fake(ctx)
    iid = add(ctx, "binance", "BTCUSDT")
    body = {"instrument_ids": [iid], "timeframes": ["1m"], "follow": True}
    r = client.post("/sync", json=body, headers=auth)
    assert r.status_code == 200, r.text
    (task_id,) = r.json()["task_ids"]
    rec = wait_done(client, ctx, task_id)
    assert rec.params["follow"] is True


# -- newest first ---------------------------------------------------------------------


GARBLED = ("provider.bad_response", "Binance sent data Quantora couldn't read.", "Later.")


@pytest.fixture
def small_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sync, "BACKFILL_WINDOW_BARS", 10)


def floor_of(ctx: EngineContext, iid: int, tf: str, source: str) -> int | None:
    """The coverage row's history floor (epoch ms), None when no older history is pending."""
    with ctx.market_db.cursor() as cur:
        row = cur.execute(
            "SELECT epoch_ms(history_floor_ts) FROM coverage "
            "WHERE instrument_id = ? AND timeframe = ? AND source = ?",
            [iid, tf, source],
        ).fetchone()
    return None if row is None or row[0] is None else int(row[0])


def fail_call(fake: FakeProvider, call: int, error: tuple[str, ...]) -> None:
    """Raise `error` once, before the first page of the provider's `call`-th fetch (1-based)."""
    failed: list[int] = []

    async def hook(ref: SymbolRef, page: int) -> None:
        if len(fake.calls) == call and page == 0 and not failed:
            failed.append(call)
            raise ProviderError(*error)

    fake.before_page = hook


async def test_first_sync_fetches_newest_first(eng: EngineContext, small_windows: None) -> None:
    fake = crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed", rec.error
    # Windows of 10 bars, from now back to the provider's earliest date.
    assert [c[1] for c in fake.calls] == [T0 + 15 * MIN, T0 + 5 * MIN, T0]
    assert rec.result is not None and rec.result["inserted"] == 25
    assert (rec.result["start_ts"], rec.result["end_ts"]) == (T0, T0 + 24 * MIN)
    c = cov(eng, iid, "1m", "binance")
    assert (c.bar_count, c.start_ts, c.end_ts) == (25, T0, T0 + 24 * MIN)
    assert floor_of(eng, iid, "1m", "binance") is None  # nothing older is pending


async def test_interrupted_backfill_resumes_in_its_window(
    eng: EngineContext, small_windows: None
) -> None:
    fake = crypto_fake(eng)
    fail_call(fake, 2, NETWORK_DOWN)
    iid = add(eng, "binance", "BTCUSDT")
    (task_id,) = sync.submit_syncs(eng, [(iid, "1m")])
    rec = await finished(eng, task_id)
    assert rec.state == "interrupted"
    assert len(bars_of(eng, iid, "1m", "binance")) == 10  # the newest window is in
    assert floor_of(eng, iid, "1m", "binance") == T0  # older history is still to come
    eng.queue.resume(task_id)
    rec = await finished(eng, task_id)
    assert rec.state == "completed", rec.error
    assert [c[1] for c in fake.calls[2:]] == [T0 + 5 * MIN, T0]
    assert len(bars_of(eng, iid, "1m", "binance")) == 25
    assert floor_of(eng, iid, "1m", "binance") is None


async def test_a_crash_after_the_first_page_still_leaves_the_floor(
    eng: EngineContext, small_windows: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The floor is written with the coverage row, so a crash between them can't leave a
    dataset that looks complete: the next sync still walks back for the older history."""
    crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    upsert = eng.coverage.upsert_from_bars

    def crash_after(*args: Any, **kwargs: Any) -> None:
        upsert(*args, **kwargs)
        raise RuntimeError("power lost")

    monkeypatch.setattr(eng.coverage, "upsert_from_bars", crash_after)
    assert (await run_sync(eng, iid, "1m")).state == "failed"
    assert floor_of(eng, iid, "1m", "binance") == T0

    monkeypatch.setattr(eng.coverage, "upsert_from_bars", upsert)
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed", rec.error
    assert len(bars_of(eng, iid, "1m", "binance")) == 25
    assert floor_of(eng, iid, "1m", "binance") is None


async def test_next_sync_catches_up_then_continues_the_backfill(
    eng: EngineContext, small_windows: None
) -> None:
    fake = crypto_fake(eng)
    fail_call(fake, 2, GARBLED)
    iid = add(eng, "binance", "BTCUSDT")
    assert (await run_sync(eng, iid, "1m")).state == "failed"
    assert floor_of(eng, iid, "1m", "binance") == T0

    fake.before_page = None
    fake.bars["1m"] = rows(T0, 30, MIN)  # five new bars since
    set_now(T0 + 30 * MIN)
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed", rec.error
    # Forward from the stored end (minus the overlap) first, then on down from the oldest bar.
    assert [c[1] for c in fake.calls[2:]] == [T0 + 22 * MIN, T0 + 5 * MIN, T0]
    assert len(bars_of(eng, iid, "1m", "binance")) == 30
    assert floor_of(eng, iid, "1m", "binance") is None


async def test_follow_sync_never_backfills(eng: EngineContext, small_windows: None) -> None:
    fake = crypto_fake(eng)
    fail_call(fake, 2, GARBLED)
    iid = add(eng, "binance", "BTCUSDT")
    assert (await run_sync(eng, iid, "1m")).state == "failed"
    fake.before_page = None
    rec = await run_sync(eng, iid, "1m", follow=True)
    assert rec.state == "completed", rec.error
    assert [c[1] for c in fake.calls[2:]] == [T0 + 22 * MIN]  # the catch-up only
    assert floor_of(eng, iid, "1m", "binance") == T0  # still pending for a full sync


async def test_history_walk_stops_after_a_month_without_bars(
    eng: EngineContext, small_windows: None
) -> None:
    daily = rows(T0 + 100 * DAY, 5, DAY)
    fake = FakeProvider("binance", ("crypto",), {"1D": daily}, earliest=date(2023, 1, 1))
    eng.providers["binance"] = fake  # type: ignore[assignment]
    set_now(T0 + 105 * DAY)
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1D")
    assert rec.state == "completed", rec.error
    # 10-day windows: the bars, then three empty windows (30 days) and it stops.
    assert [c[1] for c in fake.calls] == [T0 + d * DAY for d in (95, 85, 75, 65)]
    assert len(bars_of(eng, iid, "1D", "binance")) == 5
    assert floor_of(eng, iid, "1D", "binance") is None


async def test_a_dataset_with_no_recent_bars_still_finds_its_history(
    eng: EngineContext, small_windows: None
) -> None:
    fake = FakeProvider(
        "binance", ("crypto",), {"1D": rows(T0, 5, DAY)}, earliest=date(2023, 10, 1)
    )
    eng.providers["binance"] = fake  # type: ignore[assignment]
    set_now(T0 + 100 * DAY)  # 95 days with nothing before the newest bar
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1D")
    assert rec.state == "completed", rec.error
    assert len(bars_of(eng, iid, "1D", "binance")) == 5
    assert fake.calls[-1][1] >= _ms(date(2023, 10, 1))  # stopped short of the earliest date


async def test_a_long_empty_stretch_above_the_history_takes_few_requests(
    eng: EngineContext, small_windows: None
) -> None:
    """A delisted symbol: 5,000 empty minutes above its bars (500 windows of 10). Until a
    bar is found, each empty window is twice as wide as the last, so the walk reaches
    the bars in a handful of requests and still stores every one."""
    fake = FakeProvider("binance", ("crypto",), {"1m": rows(T0, 25, MIN)})
    eng.providers["binance"] = fake  # type: ignore[assignment]
    set_now(T0 + 5_025 * MIN)
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1m", start_ms=T0)
    assert rec.state == "completed", rec.error
    assert len(bars_of(eng, iid, "1m", "binance")) == 25
    assert len(fake.calls) <= 15


def _ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)


def _steady_then_jump(n: int, jump_at: int) -> list[dict[str, Any]]:
    """1m bars rising 0.1% a bar, with a lasting 30% jump at `jump_at`."""
    out = []
    for i in range(n):
        close = 100 * 1.001**i * (1.3 if i >= jump_at else 1.0)
        out.append({"ts": T0 + i * MIN, "open": close, "high": close * 1.0005,
                    "low": close * 0.9995, "close": close, "volume": 10.0,
                    "turnover": 1000.0, "session": "na"})  # fmt: skip
    return out


async def test_bars_either_side_of_a_window_edge_are_checked_together(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sync, "BACKFILL_WINDOW_BARS", 100)
    fake = FakeProvider("binance", ("crypto",), {"1m": _steady_then_jump(300, 200)})
    fake.max_page = 100
    eng.providers["binance"] = fake  # type: ignore[assignment]
    set_now(T0 + 300 * MIN)
    iid = add(eng, "binance", "BTCUSDT")
    rec = await run_sync(eng, iid, "1m")
    assert rec.state == "completed", rec.error
    assert [c[1] for c in fake.calls] == [T0 + 200 * MIN, T0 + 100 * MIN, T0]
    with eng.market_db.cursor() as cur:
        outliers = cur.execute(
            "SELECT epoch_ms(ts_start) FROM data_issues WHERE kind = 'outlier'"
        ).fetchall()
    # The jump opens the newest window: only the older bars show it is one.
    assert outliers == [(T0 + 200 * MIN,)]


async def test_newest_page_is_announced_first(
    eng: EngineContext, small_windows: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sync, "PUBLISH_EVERY_S", 0.0)
    crypto_fake(eng)
    iid = add(eng, "binance", "BTCUSDT")
    events = eng.bus.subscribe()
    assert (await run_sync(eng, iid, "1m")).state == "completed"
    spans = [(e["start_ts"], e["end_ts"]) for e in drain(events, "data.updated")]
    assert spans == [
        (T0 + 15 * MIN, T0 + 24 * MIN),
        (T0 + 5 * MIN, T0 + 14 * MIN),
        (T0, T0 + 4 * MIN),
    ]


async def test_unknown_provider_fails_task(eng: EngineContext) -> None:
    iid = add(eng, "kraken", "XBTUSD")
    tid = eng.queue.submit(sync.SYNC_TASK, {"instrument_id": iid, "tf": "1m"}, "background",
                           sync.SYNC_ESTIMATE)  # fmt: skip
    rec = await finished(eng, tid)
    assert rec.state == "failed" and rec.error is not None
    assert rec.error.code == "sync.no_provider"


async def test_overlap_windows() -> None:
    cal_end = ny_ms(date(2024, 7, 8), 0, 0)  # Monday; 4 July was a holiday
    start = await asyncio.to_thread(sync.overlap_start, cal_end, "1D", "equity")
    assert start == ny_ms(date(2024, 7, 1), 0, 0)  # 8, 5, 3, 2, 1 July: 5 sessions
    assert sync.overlap_start(T0, "1D", "crypto") == T0 - 4 * DAY
    assert sync.overlap_start(T0, "5m", "crypto") == T0 - 2 * 300_000
    assert sync.overlap_start(T0, "30m", "equity") == T0 - 2 * 1_800_000
    # 1W / 1M: the previous bar, never the one before it (DST and month lengths vary)
    week = ny_ms(date(2024, 11, 4), 0, 0)  # first Monday after the switch to EST
    prev_week = ny_ms(date(2024, 10, 28), 0, 0)
    assert week - 14 * DAY < sync.overlap_start(week, "1W", "equity") <= prev_week
    march = int(datetime(2024, 3, 1, tzinfo=UTC).timestamp() * 1000)
    feb = int(datetime(2024, 2, 1, tzinfo=UTC).timestamp() * 1000)
    jan = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1000)
    assert jan < sync.overlap_start(march, "1M", "crypto") <= feb


# -- symbol refresh -------------------------------------------------------------


def _ref(symbol: str, name: str) -> SymbolRef:
    return SymbolRef(
        provider="binance", provider_symbol=symbol, symbol=symbol, name=name, asset_class="crypto"
    )


def test_symbol_replace_dedupes_keep_first(ctx: EngineContext) -> None:
    universe = SymbolUniverse(ctx.market_db)
    refs = [_ref("BTCUSDT", "first"), _ref("ETHUSDT", "eth"), _ref("BTCUSDT", "second")]
    assert universe.replace("binance", refs) == 2
    got = universe.get("binance", "BTCUSDT")
    assert got is not None and got.name == "first"


async def test_refresh_symbols_task(eng: EngineContext) -> None:
    fake = crypto_fake(eng)
    fake.symbols = [_ref("BTCUSDT", "first"), _ref("ETHUSDT", "eth"), _ref("BTCUSDT", "x")]
    task_id = sync.submit_refresh(eng, "binance")
    assert sync.submit_refresh(eng, "binance") == task_id  # one refresh per provider at a time
    rec = await finished(eng, task_id)
    assert rec.state == "completed", rec.error
    assert rec.priority == "maintenance"
    assert rec.result == {"provider": "binance", "symbols": 2}
    assert [h.provider_symbol for h in eng.symbols.search("usdt")] == ["BTCUSDT", "ETHUSDT"]


async def test_refresh_symbols_offline_interrupts(eng: EngineContext) -> None:
    crypto_fake(eng)
    task_id = sync.submit_refresh(eng, "binance")
    eng.set_network_mode("offline")
    rec = await finished(eng, task_id)
    assert rec.state == "interrupted" and sync.OFFLINE_NOTE in rec.notes


# -- the API --------------------------------------------------------------------


def wait_done(client: TestClient, ctx: EngineContext, task_id: str) -> TaskRecord:
    assert client.portal is not None
    for _ in range(2000):
        rec = ctx.queue.get(task_id)
        if rec.state in _DONE:
            return rec
        client.portal.call(asyncio.sleep, 0.01)
    raise AssertionError(f"task stayed {ctx.queue.get(task_id).state}")


def test_offline_refuses_sync_routes(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    iid = add(ctx, "binance", "BTCUSDT")
    wl = client.post("/watchlists", json={"name": "Main"}, headers=auth).json()["id"]
    for path, body in (
        ("/sync", {"instrument_ids": [iid], "timeframes": ["1m"]}),
        (f"/sync/watchlist/{wl}", {"timeframes": ["1m"]}),
        ("/symbols/refresh/binance", None),
    ):
        r = client.post(path, json=body, headers=auth)
        assert r.status_code == 409, path
        assert r.json()["code"] == "network.blocked"
        assert "network mode" in (r.json()["hint"] or "").lower()
    r = client.post("/symbols/refresh/binance", headers=auth)
    assert r.json()["message"] == "Quantora is offline, so the symbol list wasn't fetched."
    assert client.get("/tasks", headers=auth).json()["items"] == []


def test_sync_route_validation(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    assert client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth).is_success
    iid = add(ctx, "binance", "BTCUSDT")
    other = add(ctx, "kraken", "XBTUSD")
    cases = [
        ({"instrument_ids": [iid, 999], "timeframes": ["1m"]}, 404, "instruments.not_found"),
        ({"instrument_ids": [iid, other], "timeframes": ["1m"]}, 422, "sync.no_provider"),
        ({"instrument_ids": [iid], "timeframes": ["1m", "2h"]}, 422, "sync.bad_timeframe"),
        ({"instrument_ids": [], "timeframes": ["1m"]}, 422, "request.invalid"),
    ]
    for body, status, code in cases:
        r = client.post("/sync", json=body, headers=auth)
        assert (r.status_code, r.json()["code"]) == (status, code), body
    r = client.post("/symbols/refresh/kraken", headers=auth)
    assert (r.status_code, r.json()["code"]) == (422, "sync.no_provider")
    assert client.get("/tasks", headers=auth).json()["items"] == []  # nothing was submitted


def test_sync_routes_submit_and_complete(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    assert client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth).is_success
    fake = crypto_fake(ctx)
    fake.symbols = [_ref("BTCUSDT", "Bitcoin")]
    btc, eth = add(ctx, "binance", "BTCUSDT"), add(ctx, "binance", "ETHUSDT")

    r = client.post("/sync", json={"instrument_ids": [btc], "timeframes": ["1m"],
                                   "start_ms": T0}, headers=auth)  # fmt: skip
    assert r.status_code == 200, r.text
    (task_id,) = r.json()["task_ids"]
    assert wait_done(client, ctx, task_id).state == "completed"
    assert ctx.queue.get(task_id).params == {"instrument_id": btc, "tf": "1m", "start_ms": T0}

    wl = client.post("/watchlists", json={"name": "Main"}, headers=auth).json()["id"]
    assert client.put(f"/watchlists/{wl}/items", json=[btc, eth], headers=auth).is_success
    r = client.post(f"/sync/watchlist/{wl}", json={"timeframes": ["1m", "1D"]}, headers=auth)
    assert r.status_code == 200, r.text
    ids = r.json()["task_ids"]
    assert len(ids) == 4
    for tid in ids:
        assert wait_done(client, ctx, tid).state == "completed"
    # Without timeframes: what each instrument already has, else the default timeframe.
    r = client.post(f"/sync/watchlist/{wl}", headers=auth)
    assert r.status_code == 200, r.text
    pairs = {(p["instrument_id"], p["tf"]) for p in
             (ctx.queue.get(t).params for t in r.json()["task_ids"])}  # fmt: skip
    assert pairs == {(btc, "1m"), (eth, "1m")}
    for tid in r.json()["task_ids"]:
        wait_done(client, ctx, tid)
    assert client.post("/sync/watchlist/999", headers=auth).status_code == 404

    r = client.post("/symbols/refresh/binance", headers=auth)
    assert r.status_code == 200, r.text
    assert wait_done(client, ctx, r.json()["id"]).state == "completed"


@pytest.mark.parametrize("mode", ["sync", "offline"])
def test_refresh_on_launch(ctx: EngineContext, mode: str) -> None:
    ctx.update_settings(SettingsPatch(refresh_on_launch=True, network_mode=mode))  # type: ignore[arg-type]
    fake = crypto_fake(ctx)
    fake.bars["1D"] = rows(T0, 3, DAY)
    set_now(T0 + 3 * DAY)
    btc = add(ctx, "binance", "BTCUSDT")
    ctx.app_db.execute("INSERT INTO watchlists (id, name, sort) VALUES (1, 'Main', 0)")
    ctx.app_db.execute(
        "INSERT INTO watchlist_items (watchlist_id, instrument_id, sort) VALUES (1, ?, 0)", (btc,)
    )
    app = create_app(ctx, TOKEN, lambda: PORT)
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
        tasks = ctx.queue.list()
        if mode == "offline":
            assert tasks == []
            return
        (task,) = tasks
        assert (task.type, task.priority) == (sync.SYNC_TASK, "maintenance")
        assert task.params == {"instrument_id": btc, "tf": "1D"}  # the default timeframe
        assert wait_done(client, ctx, task.id).state == "completed"
        assert len(bars_of(ctx, btc, "1D", "binance")) == 3


async def test_engine_kill_mid_sync_recovers_and_resumes(paths: DataPaths) -> None:
    """A kill leaves the task `running` with its page-2 checkpoint; the next engine marks
    it interrupted, and resuming it ends with the same table as a clean run."""
    first = EngineContext.create(paths, SecretStore())
    first.set_network_mode("sync")
    fake = crypto_fake(first)
    reached, never = asyncio.Event(), asyncio.Event()

    async def hang(ref: SymbolRef, page: int) -> None:
        if page == 2:
            reached.set()
            await never.wait()

    fake.before_page = hang
    x = add(first, "binance", "X")
    (task_id,) = sync.submit_syncs(first, [(x, "1m")])
    async with asyncio.timeout(10):
        await reached.wait()
    # What a kill leaves behind: the row as last written while running.
    killed = dict(first.app_db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))[0])
    assert killed["state"] == "running"
    await first.queue.shutdown(timeout_s=0.2, grace_s=0.2)
    sets = ", ".join(f"{k} = :{k}" for k in killed if k != "id")
    first.app_db.execute(f"UPDATE tasks SET {sets} WHERE id = :id", killed)
    await first.gateway.aclose()
    first.bus.close()
    first.close()

    second = EngineContext.create(paths, SecretStore())
    try:
        fake2 = crypto_fake(second)
        second.queue.recover()
        assert second.queue.get(task_id).state is TaskState.INTERRUPTED
        assert len(bars_of(second, x, "1m", "binance")) == 20
        second.queue.resume(task_id)
        rec = await finished(second, task_id)
        assert rec.state == "completed", rec.error
        assert fake2.calls == [("1m", T0 + 20 * MIN, second.rm.profile.batch_rows)]
        y = add(second, "binance", "Y")
        assert (await run_sync(second, y, "1m")).state == "completed"
        resumed, clean = bars_of(second, x, "1m", "binance"), bars_of(second, y, "1m", "binance")
        assert resumed == clean and len(clean) == 25
        with second.market_db.cursor() as cur:
            row = cur.execute(
                "SELECT count(*), count(DISTINCT ts) FROM bars WHERE instrument_id = ?", [x]
            ).fetchone()
        assert row == (25, 25)
    finally:
        await second.queue.shutdown(timeout_s=1)
        await second.gateway.aclose()
        second.bus.close()
        second.close()


# -- deleting an instrument while its tasks run -------------------------------------------


def _stored_for(ctx: EngineContext, iid: int) -> dict[str, int]:
    with ctx.market_db.cursor() as cur:
        return {
            table: int(cur.execute(
                f"SELECT count(*) FROM {table} WHERE instrument_id = ?", [iid]
            ).fetchall()[0][0])
            for table in ("bars", "coverage", "data_issues", "corporate_actions")
        }  # fmt: skip


def _held_crypto(ctx: EngineContext) -> tuple[FakeProvider, threading.Event, asyncio.Event]:
    """A sync that stores page 1 (with zero-volume issues), then holds before page 2."""
    fake = crypto_fake(ctx)
    for r in fake.bars["1m"][::3]:
        r["volume"] = 0.0  # flagged zero_volume, so data_issues get rows too
    reached, release = threading.Event(), asyncio.Event()

    async def hold(ref: SymbolRef, page: int) -> None:
        if page == 1:
            reached.set()
            await release.wait()

    fake.before_page = hold
    return fake, reached, release


def test_delete_during_a_held_sync_leaves_nothing_behind(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    assert client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth).is_success
    _, reached, release = _held_crypto(ctx)
    iid = add(ctx, "binance", "BTCUSDT")
    r = client.post("/sync", json={"instrument_ids": [iid], "timeframes": ["1m"]}, headers=auth)
    (task_id,) = r.json()["task_ids"]
    assert reached.wait(10)
    assert _stored_for(ctx, iid)["bars"] == 10  # page 1 is in

    responses: list[Any] = []
    deleter = threading.Thread(
        target=lambda: responses.append(
            client.delete(f"/instruments/{iid}?confirm=true", headers=auth)
        )
    )
    deleter.start()
    clock.sleep(0.3)  # the delete is under way while the sync still holds page 2
    assert client.portal is not None
    client.portal.call(release.set)  # page 2 is stored, then the sync sees its cancel
    deleter.join(10)
    assert not deleter.is_alive()
    (resp,) = responses
    assert resp.status_code == 200, resp.text
    assert wait_done(client, ctx, task_id).state == "cancelled"  # stopped, then deleted
    assert _stored_for(ctx, iid) == {"bars": 0, "coverage": 0, "data_issues": 0,
                                     "corporate_actions": 0}  # fmt: skip
    assert client.get(f"/instruments/{iid}/coverage", headers=auth).status_code == 404


def test_delete_while_a_task_wont_stop_is_busy(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth).is_success
    monkeypatch.setattr(context, "INSTRUMENT_STOP_TIMEOUT_S", 0.3)
    _, reached, release = _held_crypto(ctx)
    iid = add(ctx, "binance", "BTCUSDT")
    r = client.post("/sync", json={"instrument_ids": [iid], "timeframes": ["1m"]}, headers=auth)
    (task_id,) = r.json()["task_ids"]
    assert reached.wait(10)
    r = client.delete(f"/instruments/{iid}?confirm=true", headers=auth)
    assert r.status_code == 409
    assert r.json()["code"] == "instruments.busy" and r.json()["hint"]
    assert ctx.instruments.get(iid).id == iid  # nothing was deleted
    assert client.portal is not None
    client.portal.call(release.set)
    assert wait_done(client, ctx, task_id).state == "cancelled"  # it was still cancelled
    r = client.delete(f"/instruments/{iid}?confirm=true", headers=auth)
    assert r.status_code == 200, r.text  # and now it goes
    assert _stored_for(ctx, iid)["bars"] == 0


def test_delete_cancels_interrupted_tasks_of_the_instrument(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    assert client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth).is_success
    fake = crypto_fake(ctx)
    dropped: list[int] = []

    async def drop(ref: SymbolRef, page: int) -> None:
        if page == 1 and not dropped:
            dropped.append(page)
            raise ProviderError(*NETWORK_DOWN)

    fake.before_page = drop
    iid = add(ctx, "binance", "BTCUSDT")
    r = client.post("/sync", json={"instrument_ids": [iid], "timeframes": ["1m"]}, headers=auth)
    (task_id,) = r.json()["task_ids"]
    assert wait_done(client, ctx, task_id).state == "interrupted"
    r = client.delete(f"/instruments/{iid}?confirm=true", headers=auth)
    assert r.status_code == 200, r.text
    assert ctx.queue.get(task_id).state == "cancelled"  # can't be resumed into a ghost
    assert _stored_for(ctx, iid)["bars"] == 0


async def test_sync_fails_cleanly_when_its_instrument_vanishes(eng: EngineContext) -> None:
    _, reached, release = _held_crypto(eng)
    iid = add(eng, "binance", "BTCUSDT")
    (task_id,) = sync.submit_syncs(eng, [(iid, "1m")])
    async with asyncio.timeout(10):
        while not reached.is_set():
            await asyncio.sleep(0.01)
    await asyncio.to_thread(eng.instruments.delete, iid)  # behind the queue's back
    release.set()
    rec = await finished(eng, task_id)
    assert rec.state == "failed"
    assert rec.error is not None and rec.error.code == "instruments.not_found"
    assert _stored_for(eng, iid) == {"bars": 0, "coverage": 0, "data_issues": 0,
                                     "corporate_actions": 0}  # fmt: skip
