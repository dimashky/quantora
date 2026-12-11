"""XNYS session calendar: regular sessions, early closes and fixed extended-hours windows.

exchange_calendars (and pandas with it) is slow to import and slow to build, so it is
imported only inside the build, which runs lazily and is cached for the process. All
lookups afterwards are numpy operations on precomputed epoch-ms arrays.

Windows are America/New_York, decided by a bar's OPEN time. Since the 23/5 launch,
overnight starts at 21:00 the previous evening for each trading date. The day continues
with pre [04:00, open), regular [open, close), and post [close, 20:00).
Outside the calendar's bounds (before 2000-01-01 or after its end) everything is closed.
"""

import logging
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal, Self
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt

log = logging.getLogger(__name__)

SessionTag = Literal["regular", "pre", "post", "overnight", "closed"]

NY = ZoneInfo("America/New_York")
CALENDAR_START = "2000-01-01"
PRE_START = time(4, 0)
POST_END = time(20, 0)
EARLY_POST_END = time(17, 0)
REGULAR_END = time(16, 0)
OVERNIGHT_START = time(21, 0)
OVERNIGHT_LAUNCH = date(2026, 12, 6)

ALL_HOURS_SOURCE = "derived:alpaca-30m-all"
ALL_HOURS_TIMEFRAMES = frozenset({"1h", "4h", "1D", "1W", "1M"})


@dataclass(frozen=True)
class BucketWindows:
    labels: npt.NDArray[np.int64]
    starts: npt.NDArray[np.int64]
    ends: npt.NDArray[np.int64]


_STEP_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000}
_TAGS = np.array(["closed", "regular", "pre", "post", "overnight"], dtype=object)
_CLOSED, _REGULAR, _PRE, _POST, _OVERNIGHT = range(len(_TAGS))

_lock = threading.Lock()
_instance: "SessionCalendar | None" = None


def _ny_ms(day: date, at: time) -> int:
    return int(datetime.combine(day, at, tzinfo=NY).timestamp() * 1000)


def _window_opens(
    starts: npt.NDArray[np.int64], ends: npt.NDArray[np.int64], step: int
) -> npt.NDArray[np.int64]:
    """Bar opens stepping by `step` from each start, keeping every open < its end."""
    counts = np.maximum(-((starts - ends) // step), 0)  # ceil((end - start) / step)
    total = int(counts.sum())
    if total == 0:
        return np.empty(0, dtype=np.int64)
    first = np.cumsum(counts) - counts
    within = np.arange(total, dtype=np.int64) - np.repeat(first, counts)
    opens: npt.NDArray[np.int64] = np.repeat(starts, counts) + within * step
    return opens


class SessionCalendar:
    """Precomputed XNYS session boundaries as int64 epoch-ms arrays (one row per session)."""

    def __init__(
        self,
        days: npt.NDArray[np.datetime64],
        opens: npt.NDArray[np.int64],
        closes: npt.NDArray[np.int64],
    ) -> None:
        self._all_hours: dict[str, BucketWindows] = {}
        self._days = days  # datetime64[D], sorted
        self._opens = opens
        self._closes = closes
        py_days = [d.item() for d in days]
        self._pre_starts = np.array([_ny_ms(d, PRE_START) for d in py_days], dtype=np.int64)
        self._post_ends = np.array(
            [
                _ny_ms(
                    d,
                    EARLY_POST_END
                    if d > OVERNIGHT_LAUNCH and close < _ny_ms(d, REGULAR_END)
                    else POST_END,
                )
                for d, close in zip(py_days, closes, strict=True)
            ],
            dtype=np.int64,
        )
        self._session_starts = np.array(
            [
                _ny_ms(d - timedelta(days=1), OVERNIGHT_START)
                if d > OVERNIGHT_LAUNCH
                else _ny_ms(d, PRE_START)
                for d in py_days
            ],
            dtype=np.int64,
        )

    # -- construction ------------------------------------------------------

    @classmethod
    def get(cls) -> Self:
        """The process-wide calendar, built on first use (once, under a lock)."""
        global _instance
        with _lock:
            if _instance is None:
                _instance = cls._build()
            return _instance  # type: ignore[return-value]

    @classmethod
    def warm_async(cls) -> threading.Thread:
        """Build in the background on a daemon thread, so it can never delay process exit.

        Failures are logged only; `get()` builds on demand later."""

        def run() -> None:
            try:
                cls.get()
            except Exception:
                log.exception("Warming the session calendar failed; it will build on demand.")

        thread = threading.Thread(target=run, name="session-calendar-warmup", daemon=True)
        thread.start()
        return thread

    @classmethod
    def _build(cls) -> Self:
        import exchange_calendars as xc  # lazy: slow import, pulls in pandas

        end = date.today() + timedelta(days=366)
        cal = xc.get_calendar("XNYS", start=CALENDAR_START, end=end.isoformat())
        days = cal.opens.index.tz_localize(None).values.astype("datetime64[D]")
        opens = cal.opens.dt.tz_convert(None).to_numpy().astype("datetime64[ms]").astype(np.int64)
        closes = cal.closes.dt.tz_convert(None).to_numpy().astype("datetime64[ms]").astype(np.int64)
        return cls(days, opens, closes)

    # -- queries -------------------------------------------------------------

    def is_session_day(self, day: date) -> bool:
        key = np.datetime64(day, "D")
        i = int(np.searchsorted(self._days, key))
        return i < len(self._days) and bool(self._days[i] == key)

    def regular_bounds(self, day: date) -> tuple[int, int] | None:
        key = np.datetime64(day, "D")
        i = int(np.searchsorted(self._days, key))
        if i == len(self._days) or self._days[i] != key:
            return None
        return int(self._opens[i]), int(self._closes[i])

    def tag_sessions(self, ts_ms: npt.NDArray[np.int64]) -> npt.NDArray[np.object_]:
        """Vectorised `session_of` for the consolidated equity schedule."""
        ts = np.asarray(ts_ms, dtype=np.int64)
        codes = np.full(ts.shape, _CLOSED, dtype=np.int8)
        if len(self._days) == 0:
            return _TAGS[codes]
        idx = np.searchsorted(self._session_starts, ts, side="right") - 1
        safe = np.maximum(idx, 0)
        inside = (idx >= 0) & (ts < self._post_ends[safe])
        codes[inside & (ts < self._opens[safe])] = _PRE
        codes[inside & (ts >= self._opens[safe]) & (ts < self._closes[safe])] = _REGULAR
        codes[inside & (ts >= self._closes[safe])] = _POST
        codes[inside & (ts < self._pre_starts[safe])] = _OVERNIGHT
        return _TAGS[codes]

    def bar_sessions(self, ts_ms: npt.NDArray[np.int64]) -> list[str]:
        """Stored session tag, with "na" for bars outside the known schedule."""
        return ["na" if t == "closed" else str(t) for t in self.tag_sessions(ts_ms)]

    def session_of(self, ts_ms: int) -> SessionTag:
        return self.tag_sessions(np.array([ts_ms], dtype=np.int64))[0]  # type: ignore[no-any-return]

    def _bucket_windows(self, tf: str) -> BucketWindows:
        """Sorted labels and actual first/last trading instants, cached per timeframe."""
        if tf in self._all_hours:
            return self._all_hours[tf]
        if tf not in ALL_HOURS_TIMEFRAMES:
            raise ValueError(f"No all-hours equity buckets for {tf!r}.")
        if tf in ("1h", "4h"):
            step = 3_600_000 if tf == "1h" else 14_400_000
            starts = _window_opens(self._session_starts, self._post_ends, step)
            days = np.searchsorted(self._session_starts, starts, side="right") - 1
            windows = BucketWindows(
                starts, starts, np.minimum(starts + step, self._post_ends[days])
            )
        else:
            labels = self._days
            if tf == "1W":
                # 1970-01-01 was Thursday. Key each trade date to its Monday.
                labels = self._days - (self._days.astype(np.int64) + 3) % 7
            elif tf == "1M":
                labels = self._days.astype("datetime64[M]").astype("datetime64[D]")
            keys, first, counts = np.unique(labels, return_index=True, return_counts=True)
            midnight = np.array([_ny_ms(key.item(), time.min) for key in keys], dtype=np.int64)
            windows = BucketWindows(
                midnight, self._session_starts[first], self._post_ends[first + counts - 1]
            )
        self._all_hours[tf] = windows
        return windows

    def all_hours_bucket(self, ts_ms: int, tf: str) -> tuple[int, int, int] | None:
        """(chart label, first open, final close) containing a tradable instant."""
        day = int(np.searchsorted(self._session_starts, ts_ms, side="right")) - 1
        if day < 0 or ts_ms >= self._post_ends[day]:
            return None
        windows = self._bucket_windows(tf)
        i = int(np.searchsorted(windows.starts, ts_ms, side="right")) - 1
        return int(windows.labels[i]), int(windows.starts[i]), int(windows.ends[i])

    def all_hours_labels(self, tf: str, start_ms: int, end_ms: int) -> npt.NDArray[np.int64]:
        """All-hours chart labels within the inclusive range."""
        labels = self._bucket_windows(tf).labels
        return labels[labels.searchsorted(start_ms) : labels.searchsorted(end_ms, side="right")]

    def closed_all_hours_windows(self, tf: str, since: int, through: int) -> BucketWindows:
        """Windows intersecting [since, through] that have closed by through."""
        windows = self._bucket_windows(tf)
        span = slice(
            windows.ends.searchsorted(since, side="right"),
            windows.ends.searchsorted(through, side="right"),
        )
        return BucketWindows(windows.labels[span], windows.starts[span], windows.ends[span])

    def overnight_bounds(self, ts_ms: int) -> tuple[int, int] | None:
        """The overnight interval containing the instant, spanning its trade-date midnight."""
        i = int(np.searchsorted(self._session_starts, ts_ms, side="right")) - 1
        if i < 0 or ts_ms >= self._pre_starts[i]:
            return None
        return int(self._session_starts[i]), int(self._pre_starts[i])

    def overnight_intervals(self) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.int64]]:
        active = self._session_starts < self._pre_starts
        return self._session_starts[active], self._pre_starts[active]

    def had_bar_close(self, tf: str, after: int, through: int) -> bool:
        """Whether a scheduled intraday bar ended in (after, through]."""
        if after >= through:
            return False
        step = _STEP_MS[tf]
        # A recent week with sessions is sufficient even if the caller has years to catch up.
        first = max(after + 1, through - 14 * 86_400_000) - step
        return bool(self.expected_bar_opens(tf, first, through - step, "all").size)

    def expected_bar_opens(
        self,
        tf: str,
        start_ms: int,
        end_ms: int,
        sessions: Literal["regular", "all"],
    ) -> npt.NDArray[np.int64]:
        """Sorted bar opens (epoch ms) in [start_ms, end_ms] that an equity feed should have."""
        step = _STEP_MS.get(tf)
        if step is None:
            raise ValueError(f"Unsupported timeframe {tf!r}; expected one of {sorted(_STEP_MS)}.")
        if sessions not in ("regular", "all"):
            raise ValueError(f"Unsupported sessions {sessions!r}; expected 'regular' or 'all'.")
        lo = int(np.searchsorted(self._post_ends, start_ms, side="right"))
        hi = int(np.searchsorted(self._session_starts, end_ms, side="right"))
        o, c = self._opens[lo:hi], self._closes[lo:hi]
        if sessions == "regular":
            starts, ends = o, c
        else:
            starts = np.concatenate([self._session_starts[lo:hi], self._pre_starts[lo:hi], o, c])
            ends = np.concatenate([self._pre_starts[lo:hi], o, c, self._post_ends[lo:hi]])
        opens = _window_opens(starts, ends, step)
        opens = opens[(opens >= start_ms) & (opens <= end_ms)]
        opens.sort()
        return opens
