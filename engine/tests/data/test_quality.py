from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pytest

from quantora_engine.data.calendar import SessionCalendar
from quantora_engine.data.quality import Issue, record_issues, revision_issues, validate_bars
from quantora_engine.store.duckdb import MarketDB
from tests.data.test_bars import make_db

FIXTURE = Path(__file__).parent.parent / "fixtures" / "quality_aapl_30m.csv"
MIN = 60_000
HALF_HOUR = 1_800_000
T0 = 1_700_000_000_000

PAGE_SCHEMA = pa.schema(
    [
        ("ts", pa.timestamp("ms", tz="UTC")),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
        ("session", pa.string()),
    ]
)


def ms(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> int:
    return int(datetime(y, mo, d, h, mi, tzinfo=UTC).timestamp() * 1000)


def mk(
    ts: list[int],
    close: list[float] | None = None,
    volume: list[float | None] | None = None,
    session: list[str] | str = "regular",
) -> pa.Table:
    n = len(ts)
    c = close if close is not None else [100.0] * n
    return pa.table(
        {
            "ts": ts,
            "open": c,
            "high": [x + 0.1 for x in c],
            "low": [x - 0.1 for x in c],
            "close": c,
            "volume": volume if volume is not None else [100.0] * n,
            "session": [session] * n if isinstance(session, str) else session,
        },
        schema=PAGE_SCHEMA,
    )


def walk(n: int, seed: int = 1, scale: float = 0.001) -> list[float]:
    rng = np.random.default_rng(seed)
    return (100.0 * np.cumprod(1 + rng.normal(0, scale, n))).tolist()


def kinds(issues: list[Issue]) -> list[str]:
    return [i.kind for i in issues]


@pytest.fixture(scope="module")
def cal() -> SessionCalendar:
    return SessionCalendar.get()


def load_fixture() -> pa.Table:
    t = pacsv.read_csv(
        FIXTURE,
        convert_options=pacsv.ConvertOptions(
            column_types={"ts": pa.timestamp("ms", tz="UTC"), "session": pa.string()}
        ),
    )
    return t


def check(page: pa.Table, cal: SessionCalendar | None = None, **kw: object) -> list[Issue]:
    args: dict[str, object] = {
        "tf": "1m",
        "asset_class": "crypto",
        "calendar": cal,
        "prev_tail": None,
    }
    args.update(kw)
    return validate_bars(page, **args)  # type: ignore[arg-type]


def test_fixture_flags(cal: SessionCalendar) -> None:
    issues = validate_bars(
        load_fixture(), tf="30m", asset_class="equity", calendar=cal, prev_tail=None
    )
    assert sorted(kinds(issues)) == ["gap", "ohlc_invalid", "outlier", "zero_volume"]
    by_kind = {i.kind: i for i in issues}
    assert by_kind["gap"].ts_start == by_kind["gap"].ts_end == ms(2024, 7, 2, 14, 30)
    assert "10:30 and 11:00 ET" in by_kind["gap"].detail
    assert by_kind["zero_volume"].ts_start == ms(2024, 7, 1, 17, 0)
    assert by_kind["ohlc_invalid"].ts_start == ms(2024, 7, 3, 14, 0)
    assert by_kind["outlier"].ts_start == ms(2024, 7, 5, 16, 0)
    # nothing on the 07-04 holiday and nothing after the 07-03 early close (13:00 ET)
    assert not [i for i in issues if ms(2024, 7, 3, 16, 30) <= i.ts_start < ms(2024, 7, 5)]


def test_holiday_and_early_close_produce_no_gap(cal: SessionCalendar) -> None:
    opens = cal.expected_bar_opens("30m", ms(2024, 7, 1), ms(2024, 7, 6), "regular")
    assert check(mk(opens.tolist(), walk(len(opens))), cal, tf="30m", asset_class="etf") == []


def test_equity_missing_extended_hours_is_not_a_gap(cal: SessionCalendar) -> None:
    opens = cal.expected_bar_opens("30m", ms(2024, 7, 1), ms(2024, 7, 2), "all")
    sess = cal.tag_sessions(opens)
    keep = sess == "regular"  # every pre/post bar is absent from the page
    page = mk(opens[keep].tolist(), walk(int(keep.sum())))
    assert check(page, cal, tf="30m", asset_class="equity") == []


def test_consecutive_missing_bars_are_one_gap(cal: SessionCalendar) -> None:
    opens = cal.expected_bar_opens("30m", ms(2024, 7, 2), ms(2024, 7, 3), "regular").tolist()
    del opens[3:6]
    gaps = check(mk(opens, walk(len(opens))), cal, tf="30m", asset_class="equity")
    assert kinds(gaps) == ["gap"]
    assert gaps[0].ts_end - gaps[0].ts_start == 2 * HALF_HOUR
    assert "3 regular-session bars" in gaps[0].detail


def test_equity_gap_uses_prev_tail_boundary(cal: SessionCalendar) -> None:
    opens = cal.expected_bar_opens("30m", ms(2024, 7, 2), ms(2024, 7, 3), "regular").tolist()
    tail = mk(opens[:4])
    page = mk(opens[6:])  # two bars missing between tail and page
    gaps = check(page, cal, tf="30m", asset_class="equity", prev_tail=tail)
    assert [(g.ts_start, g.ts_end) for g in gaps] == [(opens[4], opens[5])]


def test_equity_without_calendar_skips_gap_check() -> None:
    page = mk([T0, T0 + 5 * HALF_HOUR], walk(2))
    assert check(page, None, tf="30m", asset_class="equity") == []


def test_equity_over_30m_has_no_gap_check(cal: SessionCalendar) -> None:
    page = mk([ms(2024, 7, 1, 4), ms(2024, 7, 3, 4)], walk(2))
    assert check(page, cal, tf="1h", asset_class="equity") == []


def test_crypto_gap() -> None:
    ts = [T0 + i * MIN for i in range(30) if i != 12]
    issues = check(mk(ts, walk(len(ts))))
    assert kinds(issues) == ["gap"]
    assert issues[0].ts_start == issues[0].ts_end == T0 + 12 * MIN
    assert "1 bar" in issues[0].detail


def test_crypto_gap_covers_every_missing_open() -> None:
    ts = [T0 + i * MIN for i in (0, 1, 2, 7, 8)]
    (gap,) = check(mk(ts))
    assert (gap.ts_start, gap.ts_end) == (T0 + 3 * MIN, T0 + 6 * MIN)
    assert "4 bars" in gap.detail


def test_crypto_gap_at_prev_tail_boundary() -> None:
    tail = mk([T0 + i * MIN for i in range(3)])
    page = mk([T0 + i * MIN for i in range(5, 9)])
    (gap,) = check(page, prev_tail=tail)
    assert (gap.ts_start, gap.ts_end) == (T0 + 3 * MIN, T0 + 4 * MIN)
    assert check(mk([T0 + i * MIN for i in range(3, 9)]), prev_tail=tail) == []


def test_crypto_weekly_has_no_gap_check() -> None:
    week = 7 * 86_400_000
    assert check(mk([T0, T0 + 3 * week]), tf="1W") == []


def test_spike_that_reverts_is_one_outlier() -> None:
    close = walk(80)
    close[50] *= 10
    # the next bar returns to the unspiked path
    issues = check(mk([T0 + i * MIN for i in range(80)], close))
    assert kinds(issues) == ["outlier"]
    assert issues[0].ts_start == T0 + 50 * MIN


def test_outlier_uses_prev_tail_for_context() -> None:
    close = walk(60)
    tail = mk([T0 + i * MIN for i in range(40)], close[:40])
    close[45] *= 10
    page = mk([T0 + i * MIN for i in range(40, 60)], close[40:])
    assert kinds(check(page, prev_tail=tail)) == ["outlier"]
    assert check(page) == []  # only 5 returns before the spike on its own


def test_opening_gap_is_not_an_outlier(cal: SessionCalendar) -> None:
    opens = cal.expected_bar_opens("30m", ms(2024, 7, 1), ms(2024, 7, 5), "regular")
    close = walk(len(opens))
    day3 = int(np.searchsorted(opens, ms(2024, 7, 3)))
    close[day3:] = [c * 1.2 for c in close[day3:]]  # +20% at the third open (after 24 returns)
    page = mk(opens.tolist(), close)
    assert check(page, cal, tf="30m", asset_class="equity") == []
    # the same lasting jump inside a 24/7 series is flagged once, not on every later bar
    assert kinds(check(mk([T0 + i * MIN for i in range(len(close))], close))) == ["outlier"]


def test_duplicate_timestamp_in_page() -> None:
    ts = [T0 + i * MIN for i in range(10)]
    ts[5] = ts[4]
    issues = check(mk(ts + [T0 + 10 * MIN]))
    dup = [i for i in issues if i.kind == "duplicate_in_source"]
    assert len(dup) == 1 and dup[0].ts_start == T0 + 4 * MIN
    assert [i.kind for i in issues if i.kind != "duplicate_in_source"] == ["gap"]  # T0+5 absent


def test_duplicate_keeps_last_occurrence() -> None:
    ts = [T0 + i * MIN for i in range(4)]
    page = mk(ts + [ts[1]], [10, 10, 10, 10, -1])  # last copy of ts[1] is invalid
    issues = check(page)
    assert sorted(kinds(issues)) == ["duplicate_in_source", "ohlc_invalid"]


def test_negative_volume() -> None:
    issues = check(mk([T0, T0 + MIN], volume=[5.0, -1.0]))
    assert kinds(issues) == ["ohlc_invalid"]
    assert "negative volume" in issues[0].detail and issues[0].ts_start == T0 + MIN


def test_null_volume_is_missing_volume() -> None:
    issues = check(mk([T0, T0 + MIN], volume=[None, 3.0]))
    assert kinds(issues) == ["missing_volume"] and issues[0].ts_start == T0


@pytest.mark.parametrize(
    ("close", "high", "low", "open_"),
    [
        (10.0, 9.0, 8.0, 9.0),  # high < close
        (10.0, 11.0, 10.5, 10.2),  # low > open and close
        (10.0, 11.0, 12.0, 10.0),  # low > high
        (0.0, 1.0, 0.0, 0.5),  # zero price
        (-1.0, 1.0, -2.0, 0.5),  # negative price
    ],
)
def test_ohlc_invalid_variants(close: float, high: float, low: float, open_: float) -> None:
    page = pa.table(
        {
            "ts": [T0], "open": [open_], "high": [high], "low": [low], "close": [close],
            "volume": [1.0], "session": ["regular"],
        },
        schema=PAGE_SCHEMA,
    )  # fmt: skip
    assert kinds(check(page)) == ["ohlc_invalid"]


def test_zero_volume_rules_by_asset_class(cal: SessionCalendar) -> None:
    ts = [ms(2024, 7, 2, 13, 0), ms(2024, 7, 2, 14, 0), ms(2024, 7, 2, 22, 0)]
    sess = ["pre", "regular", "post"]
    page = mk(ts, volume=[0.0, 0.0, 0.0], session=sess)
    eq = check(page, cal, tf="30m", asset_class="equity")
    assert [(i.kind, i.ts_start) for i in eq if i.kind == "zero_volume"] == [("zero_volume", ts[1])]
    crypto = check(page, tf="1h")
    assert sum(i.kind == "zero_volume" for i in crypto) == 3


def test_empty_page() -> None:
    assert check(mk([])) == []


def test_missing_columns_raise() -> None:
    with pytest.raises(ValueError, match="missing required columns: volume"):
        check(mk([T0]).drop_columns(["volume"]))


def test_revision_issues() -> None:
    issues = revision_issues([T0, T0 + MIN])
    assert [(i.kind, i.ts_start, i.ts_end) for i in issues] == [
        ("revised", T0, T0),
        ("revised", T0 + MIN, T0 + MIN),
    ]
    assert revision_issues([]) == []


@pytest.fixture
def db(tmp_path: Path) -> Iterator[MarketDB]:
    d = make_db(tmp_path)
    yield d
    d.close()


def stored(db: MarketDB) -> list[tuple[object, ...]]:
    with db.cursor() as cur:
        return cur.execute(
            "SELECT instrument_id, timeframe, source, kind, epoch_ms(ts_start), epoch_ms(ts_end), "
            "detail FROM data_issues ORDER BY kind, ts_start"
        ).fetchall()


def test_record_issues_is_idempotent(db: MarketDB) -> None:
    issues = [
        Issue("gap", T0, T0 + MIN, "g"),
        Issue("outlier", T0, T0, "o"),
        Issue("outlier", T0, T0, "dup in same call"),
    ]
    assert record_issues(db, 1, "1m", "binance", issues) == 2
    assert record_issues(db, 1, "1m", "binance", issues) == 0
    assert stored(db) == [
        (1, "1m", "binance", "gap", T0, T0 + MIN, "g"),
        (1, "1m", "binance", "outlier", T0, T0, "o"),
    ]
    # a different source, timeframe or instrument is a different key
    assert record_issues(db, 1, "1m", "alpaca", issues[:1]) == 1
    assert record_issues(db, 1, "5m", "binance", issues[:1]) == 1
    assert record_issues(db, 2, "1m", "binance", issues[:1]) == 1
    assert record_issues(db, 1, "1m", "binance", [Issue("gap", T0 + MIN, T0 + MIN, "x")]) == 1


def test_record_issues_empty_does_not_write(db: MarketDB, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: object) -> None:
        raise AssertionError("write must not be called")

    monkeypatch.setattr(db, "write", boom)
    assert record_issues(db, 1, "1m", "binance", []) == 0


def test_validate_250k_crypto_bars() -> None:
    n = 250_000
    ts = [T0 + i * MIN for i in range(n)]
    close = walk(n, seed=7)
    close[100_000] *= 10
    issues = check(mk(ts, close))
    assert [i.kind for i in issues] == ["outlier"]


def flagged_idx(close: list[float], **kw: object) -> list[int]:
    issues = check(mk([T0 + i * MIN for i in range(len(close))], close), **kw)
    assert {i.kind for i in issues} <= {"outlier"}
    return [(i.ts_start - T0) // MIN for i in issues]


@pytest.mark.parametrize("width", [1, 2, 3])
def test_multi_bar_spike_flags_every_bar_of_the_run(width: int) -> None:
    close = walk(80)
    for k in range(50, 50 + width):
        close[k] *= 10
    assert flagged_idx(close) == list(range(50, 50 + width))


def test_lasting_level_shift_flags_only_first_bar() -> None:
    close = walk(80)
    for k in range(50, 80):
        close[k] *= 1.2
    assert flagged_idx(close) == [50]


def test_spike_run_cut_off_by_page_end_is_flagged_in_full() -> None:
    close = walk(60)
    for k in (58, 59):
        close[k] *= 10
    assert flagged_idx(close) == [58, 59]


def test_equity_weekly_spike_is_flagged(cal: SessionCalendar) -> None:
    week = 7 * 86_400_000
    close = walk(60)
    close[45] *= 10
    page = mk([ms(2023, 1, 2, 5) + i * week for i in range(60)], close)
    issues = check(page, cal, tf="1W", asset_class="equity")
    assert [(i.kind, i.ts_start) for i in issues] == [("outlier", ms(2023, 1, 2, 5) + 45 * week)]


def test_null_timestamp_raises() -> None:
    page = pa.table(
        {
            "ts": pa.array([T0, None], pa.timestamp("ms", tz="UTC")),
            "open": [1.0, 1.0], "high": [1.0, 1.0], "low": [1.0, 1.0], "close": [1.0, 1.0],
            "volume": [1.0, 1.0], "session": ["regular", "regular"],
        },
        schema=PAGE_SCHEMA,
    )  # fmt: skip
    with pytest.raises(ValueError, match="without a timestamp"):
        check(page)


def test_equity_days_group_by_ny_date_across_utc_midnight(cal: SessionCalendar) -> None:
    # January: ET = UTC-5, so the 19:30 and 20:00-closing post bars fall on the next UTC date.
    opens = cal.expected_bar_opens("30m", ms(2024, 1, 8), ms(2024, 1, 12, 23), "all")
    close = walk(len(opens), scale=0.0005)
    ny_day = [(int(t) - 5 * 3_600_000) // 86_400_000 for t in opens]
    assert any(
        (int(t) // 86_400_000) != d for t, d in zip(opens, ny_day, strict=True)
    )  # the page does cross UTC midnight inside an NY day
    # +5% at the first pre-market bar of Wednesday: a new NY day, so no return exists for it
    wed = int(np.searchsorted(opens, ms(2024, 1, 10, 9)))
    close[wed:] = [c * 1.05 for c in close[wed:]]
    # an unrelated same-day spike remains detectable (proves the check is still live)
    spike = int(np.searchsorted(opens, ms(2024, 1, 11, 16)))
    close[spike] *= 1.3
    issues = check(mk(opens.tolist(), close), cal, tf="30m", asset_class="equity")
    assert [(i.kind, i.ts_start) for i in issues if i.kind == "outlier"] == [
        ("outlier", int(opens[spike]))
    ]


def test_flagged_return_is_excluded_from_trailing_median() -> None:
    # Quiet path alternating +-0.1%. Twelve 3-bar spikes (each followed by one quiet revert
    # bar) put 36 flagged returns against ~32 quiet ones in the trailing window. If flagged
    # returns counted, the median would jump to ~900% and the final 1.5% move (> 10x the
    # 0.1% quiet median) would pass unflagged.
    path = [100.0]
    spikes: list[int] = []
    close: list[float] = []
    n_quiet, n_spikes = 21, 12
    while len(path) < n_quiet + n_spikes * 4 + 1:
        path.append(path[-1] * (1.001 if len(path) % 2 else 1 / 1.001))
    close = path[:n_quiet]
    for _ in range(n_spikes):
        for _ in range(3):
            spikes.append(len(close))
            close.append(path[len(close)] * 10)
        close.append(path[len(close)])
    final = len(close)
    close.append(close[-1] * 1.015)
    assert flagged_idx(close) == [*spikes, final]
