"""Store-backed forecast context: no look-ahead, flags, volume, turnover, future opens."""

import asyncio
import threading
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime

import numpy as np
import pyarrow as pa
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars, read_bars
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.providers.base import bar_end_ms
from quantora_engine.data.quality import Issue, record_issues
from quantora_engine.models.catalog import CATALOG, ModelSpec
from quantora_engine.models.contract import ForecastRequest, forbidden_forecast_words
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import future_opens, load_context
from quantora_engine.models.task import submit_forecast_request
from tests.api.seed import add_instrument

MIN = 60_000


def _ms(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, *, ny: bool = False
) -> int:
    zone = NY if ny else UTC
    return int(datetime(year, month, day, hour, minute, tzinfo=zone).timestamp() * 1000)


def _store(
    ctx: EngineContext,
    instrument_id: int,
    tf: str,
    source: str,
    ts: list[int],
    *,
    session: str,
    scope: str,
    turnover_kind: str,
    volume: list[float] | None = None,
    turnover: Sequence[float | None] | None = None,
    close: list[float] | None = None,
    high: list[float] | None = None,
    low: list[float] | None = None,
) -> None:
    n = len(ts)
    closes = close if close is not None else [100.0 + i for i in range(n)]
    highs = high if high is not None else [c + 1.0 for c in closes]
    lows = low if low is not None else [c - 1.0 for c in closes]
    columns: dict[str, object] = {
        "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
        "open": closes,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": volume if volume is not None else [1000.0] * n,
        "session": [session] * n,
    }
    if turnover is not None:
        columns["turnover"] = pa.array(turnover, type=pa.float64())
    merge_bars(ctx.market_db, instrument_id, tf, source, pa.table(columns))
    ctx.coverage.upsert_from_bars(
        instrument_id, tf, source, volume_scope=scope, turnover_kind=turnover_kind
    )


def _request(instrument_id: int, **overrides: object) -> ForecastRequest:
    data: dict[str, object] = {
        "model_id": "kronos-base",
        "instrument_id": instrument_id,
        "tf": "1m",
        "context_bars": 4,
        "horizon": 2,
        "samples": 1,
        "adjust": "raw",
        "sessions": "all",
        "backend": "cpu",
    }
    data.update(overrides)
    return ForecastRequest(**data)  # type: ignore[arg-type]


def _words(error: ModelError) -> None:
    assert forbidden_forecast_words(error.message) == []
    if error.hint is not None:
        assert forbidden_forecast_words(error.hint) == []


def test_context_ignores_bars_after_as_of(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(8)]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="none",
    )
    as_of = ts[4]
    request = _request(iid, as_of=as_of, context_bars=4, source="binance")
    spec = CATALOG["kronos-base"]
    before = load_context(ctx, request, spec)
    later = [t for t in ts if t > as_of]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        later,
        session="na",
        scope="single_venue",
        turnover_kind="none",
        close=[9999.0] * len(later),
    )
    after = load_context(ctx, request, spec)
    assert before.context_hash == after.context_hash
    assert np.array_equal(before.ohlcv, after.ohlcv)
    assert np.array_equal(before.ts_context, after.ts_context)
    assert int(after.ts_context.max()) <= as_of
    assert 9999.0 not in after.ohlcv
    assert set(after.ts_context.tolist()).isdisjoint(later)


def test_fewer_bars_than_asked_is_not_padded(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(2)]
    _store(ctx, iid, "1m", "binance", ts, session="na", scope="single_venue", turnover_kind="none")
    with pytest.raises(ModelError) as caught:
        load_context(ctx, _request(iid, context_bars=6, source="binance"), CATALOG["kronos-base"])
    assert caught.value.code == "models.not_enough_bars"
    assert "2" in caught.value.message
    _words(caught.value)
    assert read_bars(ctx.market_db, iid, "1m", "binance").num_rows == 2


def test_fewer_bars_than_min_context_names_the_count(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(2)]
    _store(ctx, iid, "1m", "binance", ts, session="na", scope="single_venue", turnover_kind="none")
    spec = replace(CATALOG["kronos-base"], min_context=5)
    with pytest.raises(ModelError) as caught:
        load_context(ctx, _request(iid, context_bars=2, source="binance"), spec)
    assert caught.value.code == "models.not_enough_bars"
    assert "2" in caught.value.message
    _words(caught.value)


def test_missing_dataset_is_not_enough_bars(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    with pytest.raises(ModelError) as caught:
        load_context(ctx, _request(iid), CATALOG["kronos-base"])
    assert caught.value.code == "models.not_enough_bars"
    _words(caught.value)


def test_request_source_wins_over_the_primary(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="none",
        close=[1.0] * 4,
    )
    _store(
        ctx,
        iid,
        "1m",
        "alpaca",
        ts,
        session="na",
        scope="consolidated",
        turnover_kind="none",
        close=[2.0] * 4,
    )
    built = load_context(ctx, _request(iid, source="alpaca"), CATALOG["kronos-base"])
    assert built.source == "alpaca"
    assert built.volume_scope == "consolidated"
    assert set(built.ohlcv[:, 3].tolist()) == {2.0}


def test_flagged_bars_are_passed_as_stored_and_counted(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(6)]
    closes = [10.0, 11.0, 12.0, 80.0, 14.0, 15.0]
    highs = [c + 1.0 for c in closes]
    lows = [c - 1.0 for c in closes]
    highs[4] = 13.0
    lows[4] = 20.0
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="none",
        close=closes,
        high=highs,
        low=lows,
        volume=[1000.0, 0.0, 1000.0, 1000.0, 1000.0, 1000.0],
    )
    record_issues(
        ctx.market_db,
        iid,
        "1m",
        "binance",
        [
            Issue("gap", ts[0], ts[0], "one bar is missing"),
            Issue("zero_volume", ts[1], ts[1], "no trades"),
            Issue("outlier", ts[3], ts[3], "big move"),
            Issue("ohlc_invalid", ts[4], ts[4], "high below low"),
            Issue("revised", ts[5], ts[5], "value changed"),
        ],
    )
    built = load_context(
        ctx, _request(iid, context_bars=6, source="binance"), CATALOG["kronos-base"]
    )
    stored = read_bars(ctx.market_db, iid, "1m", "binance", sessions="all", adjust="raw")
    assert built.ohlcv.shape == (6, 5)
    assert np.allclose(built.ohlcv[:, 3], np.array(stored.column("close").to_pylist()))
    assert built.ohlcv[4, 1] == 13.0 and built.ohlcv[4, 2] == 20.0
    assert built.flagged_counts == {
        "gap": 1,
        "zero_volume": 1,
        "outlier": 1,
        "ohlc_invalid": 1,
        "revised": 1,
    }


def test_measured_volume_is_sent(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    _store(ctx, iid, "1m", "binance", ts, session="na", scope="single_venue", turnover_kind="none")
    built = load_context(ctx, _request(iid, source="binance"), CATALOG["kronos-base"])
    assert built.ohlcv.shape == (4, 5)
    assert built.volume_used is True
    assert built.missing_volume_bars == 0
    assert forbidden_forecast_words(built.volume_reason) == []


def test_one_missing_volume_bar_drops_the_column_and_names_the_count(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="none",
        volume=[1000.0, 0.0, 1000.0, 1000.0],
        close=[50.0, 51.0, 52.0, 53.0],
    )
    record_issues(
        ctx.market_db,
        iid,
        "1m",
        "binance",
        [Issue("missing_volume", ts[1], ts[1], "no volume")],
    )
    built = load_context(ctx, _request(iid, source="binance"), CATALOG["kronos-base"])
    assert built.ohlcv.shape == (4, 4)
    assert built.volume_used is False
    assert built.missing_volume_bars == 1
    assert "1" in built.volume_reason
    assert 0.0 not in built.ohlcv
    assert forbidden_forecast_words(built.volume_reason) == []


def test_omit_forces_four_columns(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    _store(ctx, iid, "1m", "binance", ts, session="na", scope="single_venue", turnover_kind="none")
    built = load_context(
        ctx, _request(iid, source="binance", volume="omit"), CATALOG["kronos-base"]
    )
    assert built.ohlcv.shape == (4, 4)
    assert built.volume_used is False
    assert forbidden_forecast_words(built.volume_reason) == []


def test_crypto_measured_turnover_is_sent(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    amounts = [10.0, 20.0, 30.0, 40.0]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="measured",
        turnover=amounts,
    )
    built = load_context(ctx, _request(iid, source="binance"), CATALOG["kronos-base"])
    assert built.turnover_kind == "measured"
    assert built.turnover is not None
    assert np.allclose(built.turnover, amounts)
    assert built.tz == "UTC"


def test_crypto_null_turnover_is_withheld(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    amounts: list[float | None] = [10.0, None, 30.0, 40.0]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="measured",
        turnover=amounts,
    )
    stored = read_bars(ctx.market_db, iid, "1m", "binance")
    assert stored.column("turnover").null_count == 1
    assert 0.0 not in stored.column("turnover").to_pylist()
    built = load_context(ctx, _request(iid, source="binance"), CATALOG["kronos-base"])
    assert built.turnover is None
    assert built.turnover_kind == "derived_by_model"


def test_equity_does_not_send_turnover(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL", "equity")
    ts = [
        _ms(2024, 12, 2, (9 * 60 + 30 + 30 * i) // 60, (30 + 30 * i) % 60, ny=True)
        for i in range(4)
    ]
    _store(
        ctx,
        iid,
        "30m",
        "alpaca",
        ts,
        session="regular",
        scope="consolidated",
        turnover_kind="measured",
        turnover=[10.0, 20.0, 30.0, 40.0],
    )
    request = _request(
        iid, tf="30m", source="alpaca", sessions="regular", context_bars=4, horizon=2
    )
    built = load_context(ctx, request, CATALOG["kronos-base"])
    assert built.turnover is None
    assert built.turnover_kind == "derived_by_model"
    assert built.tz == "America/New_York"
    assert built.volume_scope == "consolidated"


def test_no_volume_sets_turnover_kind_none(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    _store(
        ctx,
        iid,
        "1m",
        "binance",
        ts,
        session="na",
        scope="single_venue",
        turnover_kind="measured",
        turnover=[10.0, 20.0, 30.0, 40.0],
    )
    built = load_context(
        ctx, _request(iid, source="binance", volume="omit"), CATALOG["kronos-base"]
    )
    assert built.turnover is None
    assert built.turnover_kind == "none"


def test_crypto_future_steps_one_minute_and_one_month() -> None:
    last = 1_700_000_000_000
    opens = future_opens("1m", "crypto", last, 3, "all")
    assert opens.dtype == np.int64
    assert opens.tolist() == [last + MIN, last + 2 * MIN, last + 3 * MIN]
    assert opens[1] == bar_end_ms(int(opens[0]), "1m")
    november = _ms(2024, 11, 1)
    monthly = future_opens("1M", "crypto", november, 3, "all")
    assert monthly.tolist() == [_ms(2024, 12, 1), _ms(2025, 1, 1), _ms(2025, 2, 1)]


def test_equity_30m_future_skips_the_holiday_weekend_and_stops_at_the_early_close() -> None:
    last = _ms(2024, 11, 27, 15, 30, ny=True)
    opens = future_opens("30m", "equity", last, 20, "regular")
    days = [datetime.fromtimestamp(int(ts) / 1000, NY).date() for ts in opens]
    assert date(2024, 11, 28) not in days
    assert date(2024, 11, 30) not in days
    assert date(2024, 12, 1) not in days
    friday = [
        datetime.fromtimestamp(int(ts) / 1000, NY)
        for ts in opens
        if datetime.fromtimestamp(int(ts) / 1000, NY).date() == date(2024, 11, 29)
    ]
    assert [item.strftime("%H:%M") for item in friday] == [
        "09:30",
        "10:00",
        "10:30",
        "11:00",
        "11:30",
        "12:00",
        "12:30",
    ]
    monday = [
        datetime.fromtimestamp(int(ts) / 1000, NY)
        for ts in opens
        if datetime.fromtimestamp(int(ts) / 1000, NY).date() == date(2024, 12, 2)
    ]
    assert monday[0].strftime("%H:%M") == "09:30"
    assert monday[-1].strftime("%H:%M") == "15:30"


def test_equity_1h_and_4h_buckets_start_at_the_open() -> None:
    last = _ms(2024, 12, 1, 12, 0, ny=True)
    hourly = future_opens("1h", "equity", last, 7, "regular")
    assert [datetime.fromtimestamp(int(ts) / 1000, NY).strftime("%H:%M") for ts in hourly] == [
        "09:30",
        "10:30",
        "11:30",
        "12:30",
        "13:30",
        "14:30",
        "15:30",
    ]
    four = future_opens("4h", "equity", last, 4, "regular")
    labels = [datetime.fromtimestamp(int(ts) / 1000, NY) for ts in four]
    assert [(item.day, item.strftime("%H:%M")) for item in labels] == [
        (2, "09:30"),
        (2, "13:30"),
        (3, "09:30"),
        (3, "13:30"),
    ]


def test_equity_daily_weekly_and_monthly_future_stamps_are_new_york_midnights() -> None:
    last = _ms(2024, 11, 27, ny=True)
    daily = future_opens("1D", "equity", last, 4, "regular")
    assert daily.tolist() == [
        _ms(2024, 11, 29, ny=True),
        _ms(2024, 12, 2, ny=True),
        _ms(2024, 12, 3, ny=True),
        _ms(2024, 12, 4, ny=True),
    ]
    weekly = future_opens("1W", "equity", last, 3, "regular")
    assert weekly.tolist() == [
        _ms(2024, 12, 4, ny=True),
        _ms(2024, 12, 11, ny=True),
        _ms(2024, 12, 18, ny=True),
    ]
    monthly = future_opens("1M", "equity", last, 3, "regular")
    assert monthly.tolist() == [
        _ms(2024, 12, 27, ny=True),
        _ms(2025, 1, 27, ny=True),
        _ms(2025, 2, 27, ny=True),
    ]


def test_horizon_beyond_the_calendar_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Empty:
        def expected_bar_opens(self, *_args: object, **_kwargs: object) -> np.ndarray:
            return np.zeros(0, dtype=np.int64)

        def is_session_day(self, _day: date) -> bool:
            return False

    monkeypatch.setattr(SessionCalendar, "get", lambda: _Empty())
    with pytest.raises(ModelError) as caught:
        future_opens("30m", "equity", _ms(2024, 11, 27, 15, 30, ny=True), 4, "regular")
    assert caught.value.code == "models.horizon_beyond_calendar"
    _words(caught.value)


async def test_load_context_runs_off_the_event_loop(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * MIN for i in range(4)]
    _store(ctx, iid, "1m", "binance", ts, session="na", scope="single_venue", turnover_kind="none")
    seen: list[str] = []
    import quantora_engine.models.task as task_mod

    real = task_mod.load_context

    def wrapped(ectx: EngineContext, request: ForecastRequest, spec: ModelSpec) -> object:
        seen.append(threading.current_thread().name)
        return real(ectx, request, spec)

    monkeypatch.setattr(task_mod, "load_context", wrapped)
    loop_name = threading.current_thread().name
    task_id = submit_forecast_request(ctx, _request(iid, source="binance"))
    async with asyncio.timeout(20):
        while not ctx.queue.get(task_id).state.finished:
            await asyncio.sleep(0.01)
    assert seen
    assert seen[0] != loop_name
    assert "MainThread" not in seen[0]
