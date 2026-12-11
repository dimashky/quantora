import subprocess
import sys
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from quantora_engine.data import calendar as cal_mod
from quantora_engine.data.calendar import SessionCalendar

NY = ZoneInfo("America/New_York")


def ms(y: int, mo: int, d: int, h: int = 0, mi: int = 0, tz: ZoneInfo | None = None) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=tz or UTC).timestamp() * 1000)


def ny(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> int:
    return ms(y, mo, d, h, mi, NY)


@pytest.fixture(scope="module")
def cal() -> SessionCalendar:
    return SessionCalendar.get()


def day_opens(cal: SessionCalendar, y: int, mo: int, d: int, tf: str, sessions: str = "regular"):
    return cal.expected_bar_opens(tf, ny(y, mo, d), ny(y, mo, d, 23, 59), sessions)  # type: ignore[arg-type]


def test_regular_open(cal: SessionCalendar) -> None:
    assert cal.session_of(ms(2024, 7, 1, 13, 30)) == "regular"


def test_pre(cal: SessionCalendar) -> None:
    assert cal.session_of(ms(2024, 7, 1, 12, 0)) == "pre"  # 08:00 ET


def test_early_close(cal: SessionCalendar) -> None:
    assert cal.session_of(ms(2024, 7, 3, 17, 0)) == "post"  # 13:00 ET, the early close


def test_holiday_closed(cal: SessionCalendar) -> None:
    assert cal.session_of(ms(2024, 7, 4, 14, 0)) == "closed"
    assert not cal.is_session_day(date(2024, 7, 4))


def test_dst_days(cal: SessionCalendar) -> None:
    for y, mo, d in [(2024, 3, 11), (2024, 11, 4)]:
        assert cal.session_of(ny(y, mo, d, 9, 30)) == "regular"
        assert len(day_opens(cal, y, mo, d, "30m")) == 13


def test_pre_2000_import_not_crash(cal: SessionCalendar) -> None:
    assert cal.session_of(ms(1999, 12, 31, 15, 0)) == "closed"


def test_post_window_edges(cal: SessionCalendar) -> None:
    assert cal.session_of(ny(2024, 7, 1, 19, 59)) == "post"
    assert cal.session_of(ny(2024, 7, 1, 20, 0)) == "closed"
    assert cal.session_of(ny(2024, 7, 1, 3, 59)) == "closed"
    assert cal.session_of(ny(2024, 7, 1, 4, 0)) == "pre"
    assert cal.session_of(ny(2024, 7, 1, 16, 0)) == "post"


@pytest.mark.parametrize(
    ("stamp", "session"),
    [
        ((2026, 12, 3, 21, 0), "closed"),  # before launch
        ((2026, 12, 6, 20, 59), "closed"),
        ((2026, 12, 6, 21, 0), "overnight"),
        ((2026, 12, 7, 3, 59), "overnight"),
        ((2026, 12, 7, 4, 0), "pre"),
        ((2026, 12, 7, 20, 0), "closed"),
        ((2026, 12, 11, 21, 0), "closed"),  # Friday
        ((2026, 12, 24, 16, 59), "post"),  # early close
        ((2026, 12, 24, 17, 0), "closed"),
        ((2026, 12, 24, 21, 0), "closed"),  # Christmas trade date is closed
        ((2027, 1, 17, 21, 0), "closed"),  # Monday holiday
        ((2027, 1, 18, 21, 0), "overnight"),  # holiday evening reopens for Tuesday
    ],
)
def test_exchange_overnight_hours(cal: SessionCalendar, stamp: tuple, session: str) -> None:
    assert cal.session_of(ny(*stamp)) == session


def test_extended_bar_opens_include_the_previous_evenings_overnight_session(
    cal: SessionCalendar,
) -> None:
    start, end = ny(2026, 12, 6, 20), ny(2026, 12, 7, 4)
    opens = cal.expected_bar_opens("30m", start, end, "all")
    assert len(opens) == 15
    assert (opens[0], opens[-1]) == (ny(2026, 12, 6, 21), end)
    assert len(cal.expected_bar_opens("30m", start, end, "regular")) == 0


def test_follow_can_fetch_the_last_bar_then_skip_the_maintenance_break(
    cal: SessionCalendar,
) -> None:
    end = ny(2026, 12, 7, 20)
    assert cal.had_bar_close("5m", end - 1, end)
    assert not cal.had_bar_close("5m", end, ny(2026, 12, 7, 21))
    assert cal.had_bar_close("5m", end, ny(2026, 12, 7, 21, 5))


def test_early_close_day_counts(cal: SessionCalendar) -> None:
    opens = day_opens(cal, 2024, 7, 3, "30m")
    assert len(opens) == 7
    assert opens[0] == ny(2024, 7, 3, 9, 30)
    assert opens[-1] == ny(2024, 7, 3, 12, 30)


def test_all_sessions_normal_day(cal: SessionCalendar) -> None:
    opens = day_opens(cal, 2024, 7, 1, "30m", "all")
    assert len(opens) == 32
    tags = cal.tag_sessions(opens)
    assert [(tags == t).sum() for t in ("pre", "regular", "post")] == [11, 13, 8]
    assert opens[0] == ny(2024, 7, 1, 4, 0)
    assert opens[-1] == ny(2024, 7, 1, 19, 30)
    assert np.all(np.diff(opens) > 0)


def test_weekend_and_holiday_empty(cal: SessionCalendar) -> None:
    assert len(day_opens(cal, 2024, 6, 29, "1m", "all")) == 0
    assert len(day_opens(cal, 2024, 7, 4, "1m", "all")) == 0
    assert day_opens(cal, 2024, 6, 29, "5m").dtype == np.int64


def test_bad_timeframe_raises(cal: SessionCalendar) -> None:
    with pytest.raises(ValueError):
        cal.expected_bar_opens("1h", 0, 1, "regular")


def test_out_of_bounds_never_raises(cal: SessionCalendar) -> None:
    far = ms(2200, 1, 1)
    assert cal.session_of(far) == "closed"
    assert cal.session_of(0) == "closed"
    assert not cal.is_session_day(date(1999, 12, 31))
    assert not cal.is_session_day(date(2200, 1, 3))
    assert len(cal.expected_bar_opens("1m", ms(1990, 1, 1), ms(1999, 12, 31), "all")) == 0
    assert len(cal.expected_bar_opens("1m", far, far + 10**9, "all")) == 0
    clipped = cal.expected_bar_opens("30m", ms(1999, 1, 1), ny(2000, 1, 3, 23), "regular")
    assert len(clipped) == 13  # 2000-01-03 is the first session


def test_multi_year_1m_is_vectorised(cal: SessionCalendar) -> None:
    opens = cal.expected_bar_opens("1m", ny(2021, 1, 1), ny(2023, 12, 31), "regular")
    assert len(opens) > 250_000
    assert np.all(cal.tag_sessions(opens) == "regular")
    assert np.all(np.diff(opens) > 0)


def test_tag_sessions_matches_session_of(cal: SessionCalendar) -> None:
    rng = np.random.default_rng(7)
    ts = rng.integers(ms(2020, 1, 1), ms(2026, 1, 1), size=3000)
    tags = cal.tag_sessions(ts)
    assert tags.dtype == object
    assert all(type(t) is str for t in tags[:10])
    for t, tag in zip(ts.tolist(), tags.tolist(), strict=True):
        assert tag == _reference_tag(cal, t)
    assert {"regular", "pre", "post", "closed"} <= set(tags.tolist())


def _reference_tag(cal: SessionCalendar, t: int) -> str:
    """Independent scalar implementation using zoneinfo and the session day list."""
    local = datetime.fromtimestamp(t / 1000, NY)
    if not cal.is_session_day(local.date()):
        return "closed"
    i = int(np.searchsorted(cal._days, np.datetime64(local.date(), "D")))
    if t < cal._pre_starts[i] or t >= cal._post_ends[i]:
        return "closed"
    if t < cal._opens[i]:
        return "pre"
    return "regular" if t < cal._closes[i] else "post"


def test_importing_module_does_not_import_exchange_calendars() -> None:
    code = (
        "import sys; import quantora_engine.data.calendar; "
        "sys.exit(1 if 'exchange_calendars' in sys.modules else 0)"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_get_builds_once_and_caches(cal: SessionCalendar) -> None:
    assert SessionCalendar.get() is SessionCalendar.get()


def test_warm_async_uses_daemon_thread_and_swallows_failures(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(cal_mod, "_instance", None)

    def boom(cls: type[SessionCalendar]) -> SessionCalendar:
        raise RuntimeError("no calendar")

    monkeypatch.setattr(SessionCalendar, "_build", classmethod(boom))
    thread = SessionCalendar.warm_async()
    assert thread.daemon
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert "Warming the session calendar failed" in caplog.text
    assert cal_mod._instance is None


def test_all_hours_bucket_boundaries_and_period_labels(cal: SessionCalendar) -> None:
    sunday = ny(2026, 12, 6, 21)
    assert cal.all_hours_bucket(sunday, "4h") == (sunday, sunday, ny(2026, 12, 7, 1))
    assert cal.all_hours_bucket(ny(2026, 12, 7, 0, 30), "4h") == (
        sunday,
        sunday,
        ny(2026, 12, 7, 1),
    )
    assert cal.all_hours_bucket(sunday, "1D") == (ny(2026, 12, 7), sunday, ny(2026, 12, 7, 20))
    assert cal.all_hours_bucket(sunday, "1W") == (ny(2026, 12, 7), sunday, ny(2026, 12, 11, 20))
    assert cal.all_hours_bucket(sunday, "1M") == (
        ny(2026, 12, 1),
        ny(2026, 12, 1, 4),
        ny(2026, 12, 31, 20),
    )
    assert cal.all_hours_bucket(ny(2026, 12, 24, 16, 30), "4h") == (
        ny(2026, 12, 24, 13),
        ny(2026, 12, 24, 13),
        ny(2026, 12, 24, 17),
    )
    assert cal.all_hours_bucket(ny(2026, 12, 24, 17), "1h") is None
    assert cal.all_hours_labels("4h", sunday - 1, ny(2026, 12, 7, 5)).tolist() == [
        sunday,
        ny(2026, 12, 7, 1),
        ny(2026, 12, 7, 5),
    ]
