"""Bar quality validation: flag bad data, never fix it (design §5).

`validate_bars` inspects ONE raw provider page, before `merge_bars`, so duplicate
timestamps inside the page are still visible. `record_issues` stores what it found in
`data_issues`. Rules:

- ohlc_invalid: low > min(open, close), high < max(open, close), low > high, a price <= 0
  or missing, or negative volume (one issue per bar, reasons joined in `detail`).
- missing_volume: null volume.
- zero_volume: crypto always; equity/ETF only for bars whose `session` is "regular".
- duplicate_in_source: a timestamp present more than once in the page (one issue per
  timestamp). All other rules then run on the page sorted by ts, keeping the LAST
  occurrence, which is what `merge_bars` does.
- gap: equity/ETF with tf <= 30m, compared with the calendar's expected regular-session
  bar opens (holidays, early closes and extended hours never produce a gap; consecutive
  missing opens become ONE issue). Crypto with a fixed-length tf (1m..1D): any step larger
  than tf. Equity/ETF with tf > 30m and crypto 1W/1M get no gap check in Phase 1.
  An equity page validated without a calendar skips the gap check.
- outlier: |close / reference - 1| > 10 x the median |return| over the 100 returns before
  the bar (needs >= 20 unflagged ones and a median > 0). The reference is the last
  accepted close. A run of far-off bars that comes back to the reference within
  MAX_SPIKE_BARS (3) bars is a spike: every bar of the run is flagged (one bar gives
  exactly one issue). A longer run is a level shift: only its first bar is flagged and
  the reference moves to the new level. A run still undecided when the page (or the NY
  day) ends is flagged in full. Equity/ETF intraday (1m..4h) returns are only taken
  within one New York session day, so opening gaps are never flagged (and overnight
  jumps are not flagged at all); equity 1D/1W/1M use consecutive returns.

`SessionCalendar.get()` can take about a second to build and `validate_bars` is
synchronous: call it from a worker thread, never from the event loop.
"""

from bisect import bisect_left, insort
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import numpy.typing as npt
import pyarrow as pa
import pyarrow.compute as pc

from quantora_engine.data.bars import require_instrument
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.store.duckdb import MarketDB

IssueKind = Literal[
    "gap",
    "missing_volume",
    "zero_volume",
    "ohlc_invalid",
    "duplicate_in_source",
    "outlier",
    "revised",
]

OUTLIER_FACTOR = 10.0
OUTLIER_WINDOW = 100
OUTLIER_MIN_RETURNS = 20
MAX_SPIKE_BARS = 3  # a run of far-off bars longer than this is a level shift, not a spike
_INTRADAY_TFS = frozenset({"1m", "5m", "15m", "30m", "1h", "4h"})

_EQUITY_STEPS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000}
_CRYPTO_STEPS = {
    **_EQUITY_STEPS,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1D": 86_400_000,
}
_EQUITY_CLASSES = ("equity", "etf")
_I64 = npt.NDArray[np.int64]
_F64 = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Issue:
    kind: IssueKind
    ts_start: int  # epoch ms
    ts_end: int  # epoch ms
    detail: str


def _fmt(ts_ms: int, tz: ZoneInfo | None = None) -> str:
    dt = datetime.fromtimestamp(ts_ms / 1000, tz or UTC)
    return dt.strftime("%Y-%m-%d %H:%M")


def _float_col(page: pa.Table, name: str) -> _F64:
    col = page.column(name).cast(pa.float64())
    return np.asarray(pc.fill_null(col, float("nan")).to_numpy(), dtype=np.float64)


def _ts_ms(col: pa.ChunkedArray) -> _I64:
    if col.null_count:
        raise ValueError("Bar page has rows without a timestamp.")
    ms = col.cast(pa.timestamp("ms", tz="UTC")).cast(pa.int64())
    return np.asarray(ms.to_numpy(), dtype=np.int64)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def validate_bars(
    page: pa.Table,
    *,
    tf: str,
    asset_class: str,
    calendar: SessionCalendar | None,
    prev_tail: pa.Table | None = None,
) -> list[Issue]:
    """Return the quality issues in one raw page, ordered by (ts_start, kind)."""
    missing = [
        c for c in ("ts", "open", "high", "low", "close", "volume") if c not in page.column_names
    ]
    if missing:
        raise ValueError(f"Bar page is missing required columns: {', '.join(missing)}")
    if page.num_rows == 0:
        return []
    is_equity = asset_class in _EQUITY_CLASSES
    tz = NY if is_equity else None
    tz_label = "ET" if is_equity else "UTC"

    ts_raw = _ts_ms(page.column("ts"))
    order = np.argsort(ts_raw, kind="stable")
    ts_sorted = ts_raw[order]
    issues: list[Issue] = []

    # duplicate_in_source, then keep the last occurrence of each ts
    same_next = ts_sorted[1:] == ts_sorted[:-1]
    for t in np.unique(ts_sorted[:-1][same_next]).tolist():
        n = int((ts_sorted == t).sum())
        issues.append(
            Issue(
                "duplicate_in_source",
                t,
                t,
                f"The source sent {n} bars for {_fmt(t, tz)} {tz_label}; the last one was used.",
            )
        )
    keep = np.ones(len(order), dtype=bool)
    keep[:-1] = ~same_next
    idx = order[keep]
    ts = ts_raw[idx]

    def col(name: str) -> _F64:
        return _float_col(page, name)[idx]

    o, h, lo, c, v = col("open"), col("high"), col("low"), col("close"), col("volume")

    issues += _ohlc_issues(ts, o, h, lo, c, v, tz, tz_label)

    for t in ts[np.isnan(v)].tolist():
        issues.append(Issue("missing_volume", t, t, "No volume was reported for this bar."))

    zero = v == 0
    if is_equity:
        if "session" in page.column_names:
            sess = page.column("session").to_numpy(zero_copy_only=False)[idx]
            zero &= sess == "regular"
    elif asset_class != "crypto":
        zero[:] = False
    for t in ts[zero].tolist():
        issues.append(Issue("zero_volume", t, t, "Volume is zero for this bar."))

    tail_ts = _tail_ts(prev_tail)
    issues += _gap_issues(ts, tf, asset_class, calendar, tail_ts, tz, tz_label)
    issues += _outlier_issues(ts, c, tf, is_equity, prev_tail)

    issues.sort(key=lambda i: (i.ts_start, i.kind))
    return issues


def _tail_ts(prev_tail: pa.Table | None) -> int | None:
    if prev_tail is None or prev_tail.num_rows == 0:
        return None
    return int(_ts_ms(prev_tail.column("ts")).max())


def _ohlc_issues(
    ts: _I64,
    o: _F64,
    h: _F64,
    lo: _F64,
    c: _F64,
    v: _F64,
    tz: ZoneInfo | None,
    tz_label: str,
) -> list[Issue]:
    with np.errstate(invalid="ignore"):
        prices = np.stack([o, h, lo, c])
        reasons: list[tuple[str, npt.NDArray[np.bool_]]] = [
            ("a price is missing or not positive", ~np.all(prices > 0, axis=0)),
            ("low is above the open or close", lo > np.minimum(o, c)),
            ("high is below the open or close", h < np.maximum(o, c)),
            ("low is above high", lo > h),
            ("negative volume", v < 0),
        ]
    bad = np.zeros(len(ts), dtype=bool)
    for _, m in reasons:
        bad |= m
    out = []
    for i in np.flatnonzero(bad).tolist():
        why = "; ".join(text for text, m in reasons if m[i])
        t = int(ts[i])
        out.append(Issue("ohlc_invalid", t, t, f"Bar at {_fmt(t, tz)} {tz_label}: {why}."))
    return out


def _gap_issues(
    ts: _I64,
    tf: str,
    asset_class: str,
    calendar: SessionCalendar | None,
    tail_last: int | None,
    tz: ZoneInfo | None,
    tz_label: str,
) -> list[Issue]:
    if asset_class in _EQUITY_CLASSES:
        step = _EQUITY_STEPS.get(tf)
        if step is None or calendar is None:
            return []
        lo = tail_last + step if tail_last is not None and tail_last < ts[0] else int(ts[0])
        hi = int(ts[-1])
        if lo > hi:
            return []
        expected = calendar.expected_bar_opens(tf, lo, hi, "regular")
        gone = np.setdiff1d(expected, ts, assume_unique=True)
        if len(gone) == 0:
            return []
        pos = np.searchsorted(expected, gone)
        cuts = np.flatnonzero(np.diff(pos) != 1) + 1
        out = []
        for grp in np.split(gone, cuts):
            first, last = int(grp[0]), int(grp[-1])
            d0, d1 = _fmt(first, NY), _fmt(last + step, NY)
            if d0[:10] == d1[:10]:
                span = f"between {d0[11:]} and {d1[11:]} ET on {d0[:10]}"
            else:
                span = f"between {d0} and {d1} ET"
            out.append(
                Issue(
                    "gap",
                    first,
                    last,
                    f"Expected {_plural(len(grp), 'regular-session bar')} {span}; none received.",
                )
            )
        return out

    if asset_class == "crypto" and tf in _CRYPTO_STEPS:
        step = _CRYPTO_STEPS[tf]
        series = ts
        if tail_last is not None and tail_last < ts[0]:
            series = np.concatenate([np.array([tail_last], dtype=np.int64), ts])
        jumps = np.flatnonzero(np.diff(series) > step)
        out = []
        for j in jumps.tolist():
            a, b = int(series[j]), int(series[j + 1])
            first = a + step
            last = max(first, b - step)
            n = max(1, (b - a) // step - 1)
            out.append(
                Issue(
                    "gap",
                    first,
                    last,
                    f"Expected {_plural(n, 'bar')} between {_fmt(first, tz)} and "
                    f"{_fmt(b, tz)} {tz_label}; none received.",
                )
            )
        return out
    return []


def _outlier_issues(
    ts: _I64, close: _F64, tf: str, is_equity: bool, prev_tail: pa.Table | None
) -> list[Issue]:
    n_page = len(ts)
    all_ts, all_close = ts, close
    if prev_tail is not None and prev_tail.num_rows:
        t_ts = _ts_ms(prev_tail.column("ts"))
        t_close = _float_col(prev_tail, "close")
        order = np.argsort(t_ts, kind="stable")
        t_ts, t_close = t_ts[order], t_close[order]
        before = t_ts < ts[0]
        t_ts = t_ts[before][-(OUTLIER_WINDOW + 1) :]
        t_close = t_close[before][-(OUTLIER_WINDOW + 1) :]
        all_ts = np.concatenate([t_ts, ts])
        all_close = np.concatenate([t_close, close])
    n_tail = len(all_ts) - n_page

    if is_equity and tf in _INTRADAY_TFS:  # returns never span a New York session day
        local = pa.array(all_ts, pa.timestamp("ms", tz="UTC")).cast(
            pa.timestamp("ms", tz="America/New_York")
        )
        group = np.asarray(pc.floor_temporal(local, unit="day").cast(pa.int64()).to_numpy())
    else:
        group = np.zeros(len(all_ts), dtype=np.int64)

    closes = all_close.tolist()
    groups = group.tolist()
    stamps = all_ts.tolist()
    ok = (np.isfinite(all_close) & (all_close > 0)).tolist()

    window: deque[float | None] = deque()  # last 100 return slots; None = flagged/no value
    sorted_abs: list[float] = []  # unflagged |returns| in the window, ascending
    ref: float | None = None
    ref_group: int | None = None
    run: list[tuple[int, float, float]] = []  # (index, move vs ref, median) of far bars
    out: list[Issue] = []

    def flag(entries: list[tuple[int, float, float]]) -> None:
        for i, move, med in entries:
            if i >= n_tail:
                t = stamps[i]
                out.append(
                    Issue(
                        "outlier",
                        t,
                        t,
                        f"Close moved {move * 100:+.1f}% from the last good close, more than "
                        f"{OUTLIER_FACTOR:g} times the typical move ({med * 100:.2f}%).",
                    )
                )

    def push(value: float | None) -> None:
        if len(window) == OUTLIER_WINDOW:
            old = window.popleft()
            if old is not None:
                del sorted_abs[bisect_left(sorted_abs, old)]
        window.append(value)
        if value is not None:
            insort(sorted_abs, value)

    for i in range(len(closes)):
        if not ok[i]:
            continue
        cl = closes[i]
        if ref is None or groups[i] != ref_group:
            flag(run)  # a run cut off by a new day is decided with what we have
            run = []
            ref, ref_group = cl, groups[i]
            continue
        move = cl / ref - 1.0
        n = len(sorted_abs)
        med = 0.0
        far = False
        if n >= OUTLIER_MIN_RETURNS:
            mid = n // 2
            med = sorted_abs[mid] if n % 2 else (sorted_abs[mid - 1] + sorted_abs[mid]) / 2
            far = med > 0 and abs(move) > OUTLIER_FACTOR * med
        if not far:
            flag(run)  # the run came back to the reference: every bar of it is an outlier
            run = []
            push(abs(move))
            ref = cl
            continue
        run.append((i, move, med))
        push(None)
        if len(run) > MAX_SPIKE_BARS:
            flag(run[:1])  # lasting level shift: only its first bar is an outlier
            run = []
            ref = cl
    flag(run)  # page ended while undecided: flagging is never destructive
    return out


def revision_issues(revised_ts: list[int]) -> list[Issue]:
    """Issues for bars whose stored values were changed by a later merge (epoch ms)."""
    return [
        Issue("revised", t, t, "The source revised this bar after it was first stored.")
        for t in revised_ts
    ]


def record_issues(
    db: MarketDB, instrument_id: int, tf: str, source: str, issues: list[Issue]
) -> int:
    """Insert issues not already stored for (instrument, tf, source, kind, ts_start).
    Raises NotFound (`instruments.not_found`) if the instrument isn't in the library."""
    unique: dict[tuple[str, int], Issue] = {}
    for i in issues:
        unique.setdefault((i.kind, i.ts_start), i)
    if not unique:
        return 0
    items = list(unique.values())
    incoming = pa.table(
        {
            "kind": pa.array([i.kind for i in items], pa.string()),
            "ts_start": pa.array([i.ts_start for i in items], pa.int64()).cast(
                pa.timestamp("ms", tz="UTC")
            ),
            "ts_end": pa.array([i.ts_end for i in items], pa.int64()).cast(
                pa.timestamp("ms", tz="UTC")
            ),
            "detail": pa.array([i.detail for i in items], pa.string()),
        }
    )

    def work(cur: duckdb.DuckDBPyConnection) -> int:
        require_instrument(cur, instrument_id)
        cur.register("incoming_issues", incoming)
        try:
            rows = cur.execute(
                """
                INSERT INTO data_issues
                    (instrument_id, timeframe, source, ts_start, ts_end, kind, detail)
                SELECT ?, ?, ?, n.ts_start, n.ts_end, n.kind, n.detail
                FROM incoming_issues n
                WHERE NOT EXISTS (
                    SELECT 1 FROM data_issues d
                    WHERE d.instrument_id = ? AND d.timeframe = ? AND d.source = ?
                      AND d.kind = n.kind AND d.ts_start = n.ts_start
                )
                RETURNING id
                """,
                [instrument_id, tf, source, instrument_id, tf, source],
            ).fetchall()
        finally:
            cur.unregister("incoming_issues")
        return len(rows)

    return db.write(work)
