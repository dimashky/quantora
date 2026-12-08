"""Turn stored bars into the arrays a worker sees. Zeros are not treated as measured volume."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Literal, Protocol

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from quantora_engine.data.bars import read_bars
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.coverage import Coverage, CoverageRepo
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT, flag_page
from quantora_engine.data.providers.base import bar_end_ms
from quantora_engine.models.contract import ForecastRequest, context_hash
from quantora_engine.models.errors import ModelError

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext


class ContextSpec(Protocol):
    @property
    def min_context(self) -> int: ...


_Market = Literal["crypto", "equity"]
_TurnoverKind = Literal["measured", "derived_by_model", "none"]
_Sessions = Literal["regular", "all"]
_INTRADAY = {"1m", "5m", "15m", "30m"}
_BUCKET_MIN = {"1h": 60, "4h": 240}
_DAY_MS = 86_400_000
_WINDOW_DAYS = (*range(30, 400, 30), 400)
_FLAG_BITS = {"gap": GAP_BIT, **KIND_BITS}


@dataclass(frozen=True)
class ModelInput:
    ts_context: np.ndarray
    ohlcv: np.ndarray
    flags: np.ndarray
    ts_future: np.ndarray
    volume_used: bool
    volume_reason: str
    missing_volume_bars: int
    context_hash: str
    turnover: np.ndarray | None = None
    turnover_kind: _TurnoverKind = "none"
    tz: str = "UTC"
    volume_scope: str = "unknown"
    source: str = ""
    first_ts: int | None = None
    last_ts: int | None = None
    flagged_counts: dict[str, int] = field(default_factory=dict)


def build_model_input(
    ts: np.ndarray,
    ohlcv: np.ndarray,
    flags: np.ndarray,
    *,
    as_of: int,
    context_bars: int,
    future_ts: np.ndarray,
    volume_mode: str,
) -> ModelInput:
    """Keep bars at or before `as_of`. Later bars are not read into the hash."""
    chosen = ts <= as_of
    ts_c = ts[chosen][-context_bars:]
    values = ohlcv[chosen][-context_bars:]
    flag_c = flags[chosen][-context_bars:]
    missing = int(np.sum((flag_c.astype(np.uint32) & MISSING_VOLUME_BIT) != 0))
    if volume_mode == "omit" or missing:
        sent = values[:, :4] if values.shape[1] >= 5 else values
        used = False
        reason = (
            "Volume was omitted because you asked to leave it out."
            if volume_mode == "omit"
            else f"Volume was omitted because {missing} context bars have no measured volume."
        )
    else:
        sent = values
        used = True
        reason = "Every context bar has a measured volume, so volume was sent to the model."
    first = int(ts_c[0]) if ts_c.size else None
    last = int(ts_c[-1]) if ts_c.size else None
    return ModelInput(
        ts_context=ts_c,
        ohlcv=sent,
        flags=flag_c,
        ts_future=future_ts,
        volume_used=used,
        volume_reason=reason,
        missing_volume_bars=missing,
        context_hash=context_hash(sent),
        first_ts=first,
        last_ts=last,
        flagged_counts=_flag_counts(flag_c),
    )


def load_context(ectx: EngineContext, request: ForecastRequest, spec: ContextSpec) -> ModelInput:
    """Read one context window from the store. Call it with asyncio.to_thread."""
    repo = CoverageRepo(ectx.market_db)
    source = request.source or repo.primary_source(request.instrument_id, request.tf)
    coverage = _coverage(repo, request.instrument_id, request.tf, source)
    need = max(spec.min_context, request.context_bars)
    if source is None or coverage is None:
        raise _not_enough(0, need)
    market = _market(ectx, request.instrument_id)
    as_of = request.as_of
    if as_of is None:
        latest = read_bars(
            ectx.market_db,
            request.instrument_id,
            request.tf,
            source,
            limit=1,
            sessions=request.sessions,
            adjust="raw",
        )
        if latest.num_rows == 0:
            raise _not_enough(0, need)
        as_of = _epoch_ms(latest)
    page = read_bars(
        ectx.market_db,
        request.instrument_id,
        request.tf,
        source,
        before=as_of + 1,
        limit=request.context_bars,
        sessions=request.sessions,
        adjust=request.adjust,
    )
    page = flag_page(
        ectx.market_db, page, request.instrument_id, request.tf, source, request.sessions
    )
    if page.num_rows < need:
        raise _not_enough(page.num_rows, need)
    ts = _int_column(page, "ts")
    ohlcv = np.column_stack(
        [_float_column(page, name) for name in ("open", "high", "low", "close", "volume")]
    )
    flags = np.asarray(page.column("flags").to_numpy(), dtype=np.uint8)
    last_ts = int(ts[-1])
    future = future_opens(request.tf, market, last_ts, request.horizon, request.sessions)
    built = build_model_input(
        ts,
        ohlcv,
        flags,
        as_of=as_of,
        context_bars=request.context_bars,
        future_ts=future,
        volume_mode=request.volume,
    )
    chosen = ts <= as_of
    turnover = _float_filled(page, "turnover")[chosen][-request.context_bars :]
    nulls = _nulls(page, "turnover")[chosen][-request.context_bars :]
    sent, kind = _turnover(built.volume_used, market, coverage.turnover_kind, turnover, nulls)
    return replace(
        built,
        turnover=sent,
        turnover_kind=kind,
        tz="UTC" if market == "crypto" else "America/New_York",
        volume_scope=_scope_name(coverage.volume_scope),
        source=source,
    )


def future_opens(
    tf: str,
    market: _Market,
    last_ts: int,
    horizon: int,
    sessions: _Sessions,
) -> np.ndarray:
    """Future bar opens after `last_ts`. Equity session work uses the XNYS calendar."""
    if market == "crypto":
        return _step_opens(tf, last_ts, horizon)
    if tf in _INTRADAY:
        return _within_window(
            last_ts,
            horizon,
            lambda end: SessionCalendar.get().expected_bar_opens(tf, last_ts + 1, end, sessions),
        )
    if tf in _BUCKET_MIN:
        length_ms = _BUCKET_MIN[tf] * 60_000

        def buckets(end: int) -> np.ndarray:
            opens = SessionCalendar.get().expected_bar_opens("30m", last_ts + 1, end, "regular")
            starts = _bucket_starts(opens, length_ms)
            return starts[starts > last_ts]

        return _within_window(last_ts, horizon, buckets)
    if tf == "1D":
        return _session_days(last_ts, horizon)
    if tf == "1W":
        return _stepped_days(last_ts, horizon, days=7)
    if tf == "1M":
        return _stepped_months(last_ts, horizon)
    raise _beyond_calendar()


def _flag_counts(flags: np.ndarray) -> dict[str, int]:
    masks = flags.astype(np.uint32)
    counts: dict[str, int] = {}
    for name, bit in _FLAG_BITS.items():
        count = int(np.sum((masks & bit) != 0))
        if count:
            counts[name] = count
    return counts


def _not_enough(have: int, need: int) -> ModelError:
    return ModelError(
        "models.not_enough_bars",
        f"This dataset has {have} bars and the request needs {need}.",
        "Sync or import more bars. Quantora does not pad a short context.",
        status=422,
    )


def _beyond_calendar() -> ModelError:
    return ModelError(
        "models.horizon_beyond_calendar",
        "The calendar does not cover that many bars ahead.",
        "Choose a shorter horizon.",
        status=422,
    )


def _market(ectx: EngineContext, instrument_id: int) -> _Market:
    instrument = ectx.instruments.get(instrument_id)
    if instrument.asset_class == "crypto":
        return "crypto"
    return "equity"


def _coverage(
    repo: CoverageRepo, instrument_id: int, tf: str, source: str | None
) -> Coverage | None:
    if source is None:
        return None
    for row in repo.get(instrument_id):
        if row.timeframe == tf and row.source == source:
            return row
    return None


def _turnover(
    volume_used: bool,
    market: _Market,
    coverage_kind: str,
    values: np.ndarray,
    nulls: np.ndarray,
) -> tuple[np.ndarray | None, _TurnoverKind]:
    if not volume_used:
        return None, "none"
    # Equities do not send turnover. The model derives amount when volume is present.
    if market == "crypto" and coverage_kind == "measured" and not bool(np.any(nulls)):
        return np.ascontiguousarray(values, dtype=np.float64), "measured"
    return None, "derived_by_model"


def _scope_name(value: str) -> str:
    if value in {"single_venue", "consolidated", "unknown"}:
        return value
    return "unknown"


def _epoch_ms(page: pa.Table) -> int:
    return int(page.column("ts")[0].cast(pa.int64()).as_py())


def _int_column(page: pa.Table, name: str) -> np.ndarray:
    return np.asarray(page.column(name).cast(pa.int64()).to_numpy(), dtype=np.int64)


def _float_column(page: pa.Table, name: str) -> np.ndarray:
    return np.asarray(page.column(name).to_numpy(), dtype=np.float64)


def _float_filled(page: pa.Table, name: str) -> np.ndarray:
    filled = pc.fill_null(page.column(name), float("nan"))
    return np.asarray(filled.to_numpy(), dtype=np.float64)


def _nulls(page: pa.Table, name: str) -> np.ndarray:
    return ~np.isfinite(_float_filled(page, name))


def _step_opens(tf: str, last_ts: int, horizon: int) -> np.ndarray:
    out = np.empty(horizon, dtype=np.int64)
    cursor = last_ts
    for index in range(horizon):
        cursor = bar_end_ms(cursor, tf)
        out[index] = cursor
    return out


def _within_window(last_ts: int, horizon: int, collect: Callable[[int], np.ndarray]) -> np.ndarray:
    found = np.empty(0, dtype=np.int64)
    for days in _WINDOW_DAYS:
        found = np.asarray(collect(last_ts + days * _DAY_MS), dtype=np.int64)
        if len(found) >= horizon:
            return found[:horizon]
    raise _beyond_calendar()


def _bucket_starts(opens: np.ndarray, length_ms: int) -> np.ndarray:
    if len(opens) == 0:
        return np.empty(0, dtype=np.int64)
    buckets: list[int] = []
    seen: set[int] = set()
    for ts in opens:
        day = datetime.fromtimestamp(int(ts) / 1000, tz=NY).date()
        anchor = int(datetime.combine(day, time(9, 30), tzinfo=NY).timestamp() * 1000)
        bucket = anchor + ((int(ts) - anchor) // length_ms) * length_ms
        if bucket not in seen:
            seen.add(bucket)
            buckets.append(bucket)
    return np.asarray(buckets, dtype=np.int64)


def _session_days(last_ts: int, horizon: int) -> np.ndarray:
    calendar = SessionCalendar.get()
    day = _ny_day(last_ts) + timedelta(days=1)
    limit = _ny_day(last_ts) + timedelta(days=400)
    found: list[int] = []
    while len(found) < horizon and day <= limit:
        if calendar.is_session_day(day):
            found.append(_ny_midnight(day))
        day += timedelta(days=1)
    if len(found) < horizon:
        raise _beyond_calendar()
    return np.asarray(found, dtype=np.int64)


def _stepped_days(last_ts: int, horizon: int, *, days: int) -> np.ndarray:
    start = _ny_day(last_ts)
    found = [_ny_midnight(start + timedelta(days=days * step)) for step in range(1, horizon + 1)]
    return np.asarray(found, dtype=np.int64)


def _stepped_months(last_ts: int, horizon: int) -> np.ndarray:
    start = _ny_day(last_ts)
    found = [_ny_midnight(_add_months(start, step)) for step in range(1, horizon + 1)]
    return np.asarray(found, dtype=np.int64)


def _add_months(day: date, months: int) -> date:
    index = day.month - 1 + months
    year = day.year + index // 12
    month = index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _ny_day(ts_ms: int) -> date:
    return datetime.fromtimestamp(ts_ms / 1000, tz=NY).date()


def _ny_midnight(day: date) -> int:
    return int(datetime.combine(day, time(0, 0), tzinfo=NY).timestamp() * 1000)
