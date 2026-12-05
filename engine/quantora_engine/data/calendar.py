"""XNYS session calendar: regular sessions, early closes and fixed extended-hours windows.

exchange_calendars (and pandas with it) is slow to import and slow to build, so it is
imported only inside the build, which runs lazily and is cached for the process. All
lookups afterwards are numpy operations on precomputed epoch-ms arrays.

Windows are America/New_York, decided by a bar's OPEN time. On a session day:
pre [04:00, open), regular [open, close), post [close, 20:00); anything else is closed.
Outside the calendar's bounds (before 2000-01-01 or after its end) everything is closed.
"""

import logging
import threading
from datetime import date, datetime, time, timedelta
from typing import Literal, Self
from zoneinfo import ZoneInfo

import numpy as np
import numpy.typing as npt

log = logging.getLogger(__name__)

SessionTag = Literal["regular", "pre", "post", "closed"]

NY = ZoneInfo("America/New_York")
CALENDAR_START = "2000-01-01"
PRE_START = time(4, 0)
POST_END = time(20, 0)

_STEP_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000}
_TAGS = np.array(["closed", "regular", "pre", "post"], dtype=object)
_CLOSED, _REGULAR, _PRE, _POST = 0, 1, 2, 3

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
        self._days = days  # datetime64[D], sorted
        self._opens = opens
        self._closes = closes
        py_days = [d.item() for d in days]
        self._pre_starts = np.array([_ny_ms(d, PRE_START) for d in py_days], dtype=np.int64)
        self._post_ends = np.array([_ny_ms(d, POST_END) for d in py_days], dtype=np.int64)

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

    def tag_sessions(self, ts_ms: npt.NDArray[np.int64]) -> npt.NDArray[np.object_]:
        """Vectorised `session_of`: an object array of "regular"|"pre"|"post"|"closed"."""
        ts = np.asarray(ts_ms, dtype=np.int64)
        codes = np.full(ts.shape, _CLOSED, dtype=np.int8)
        if len(self._days) == 0:
            return _TAGS[codes]
        idx = np.searchsorted(self._pre_starts, ts, side="right") - 1
        safe = np.maximum(idx, 0)
        inside = (idx >= 0) & (ts < self._post_ends[safe])
        codes[inside & (ts < self._opens[safe])] = _PRE
        codes[inside & (ts >= self._opens[safe]) & (ts < self._closes[safe])] = _REGULAR
        codes[inside & (ts >= self._closes[safe])] = _POST
        return _TAGS[codes]

    def bar_sessions(self, ts_ms: npt.NDArray[np.int64]) -> list[str]:
        """The `session` stored on bars opening at `ts_ms`: regular|pre|post, or "na" for a
        bar outside every window (the bars schema has no "closed")."""
        return ["na" if t == "closed" else str(t) for t in self.tag_sessions(ts_ms)]

    def session_of(self, ts_ms: int) -> SessionTag:
        return self.tag_sessions(np.array([ts_ms], dtype=np.int64))[0]  # type: ignore[no-any-return]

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
        hi = int(np.searchsorted(self._pre_starts, end_ms, side="right"))
        o, c = self._opens[lo:hi], self._closes[lo:hi]
        if sessions == "regular":
            starts, ends = o, c
        else:
            starts = np.concatenate([self._pre_starts[lo:hi], o, c])
            ends = np.concatenate([o, c, self._post_ends[lo:hi]])
        opens = _window_opens(starts, ends, step)
        opens = opens[(opens >= start_ms) & (opens <= end_ms)]
        opens.sort()
        return opens
