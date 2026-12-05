from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest

from quantora_engine.data.bars import merge_bars, read_bars
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.coverage import CoverageRepo
from quantora_engine.data.derive import derive_rth
from quantora_engine.data.quality import Issue, record_issues
from quantora_engine.store.duckdb import MarketDB
from tests.data.test_bars import make_db, page, ts_list

SRC = "alpaca"
TARGET = "derived:alpaca-30m"
HALF = 1_800_000


@pytest.fixture
def db(tmp_path: Path) -> Iterator[MarketDB]:
    d = make_db(tmp_path)
    yield d
    d.close()


def ny_ms(day: date, hh: int, mm: int) -> int:
    return int(datetime.combine(day, time(hh, mm), tzinfo=NY).timestamp() * 1000)


def seed_30m(
    db: MarketDB,
    day: date,
    *,
    skip: tuple[int, ...] = (),
    extended: bool = False,
    vwap: bool = True,
) -> list[int]:
    """Regular 30m bars for `day` (index i: open = 09:30 + i*30m); returns their open ts."""
    start = ny_ms(day, 9, 30)
    opens = [int(o) for o in SessionCalendar.get().expected_bar_opens(
        "30m", start, start + 7 * 3_600_000 - 1, "regular")]  # fmt: skip
    rows = []
    for i, ts in enumerate(opens):
        if i in skip:
            continue
        rows.append({"ts": ts, "open": 100.0 + i, "high": 110.0 + i, "low": 90.0 - i,
                     "close": 101.0 + i, "volume": 10.0 * (i + 1),
                     "vwap": 100.0 + i if vwap else None,
                     "turnover": 1000.0 * (i + 1), "trade_count": i + 1})  # fmt: skip
    if extended:
        for ts in (ny_ms(day, 9, 0), ny_ms(day, 16, 0)):
            rows.append({"ts": ts, "open": 1.0, "high": 1e6, "low": 0.5, "close": 2.0,
                         "volume": 999.0, "session": "pre" if ts < start else "post"})  # fmt: skip
    merge_bars(db, 1, "30m", SRC, page(rows))
    CoverageRepo(db).upsert_from_bars(1, "30m", SRC, volume_scope="consolidated",
                                      turnover_kind="reported")  # fmt: skip
    return opens


def derived(db: MarketDB, tf: str) -> list[dict[str, object]]:
    return read_bars(db, 1, tf, TARGET).to_pylist()


def test_derive_1h_volume_sum(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    opens = seed_30m(db, day)
    assert len(opens) == 13
    r = derive_rth(db, 1, "1h", since_ms=None)
    assert r.inserted == 7
    t = read_bars(db, 1, "1h", TARGET)
    assert ts_list(t) == [ny_ms(day, 9, 30) + i * 3_600_000 for i in range(7)]
    assert sum(t.column("volume").to_pylist()) == sum(10.0 * (i + 1) for i in range(13))
    assert t.column("open").to_pylist()[0] == 100.0
    assert t.column("close").to_pylist()[-1] == 101.0 + 12  # last bar is the 30m partial
    assert t.column("volume").to_pylist()[-1] == 130.0
    assert set(t.column("session").to_pylist()) == {"regular"}


def test_derive_early_close(db: MarketDB) -> None:
    day = date(2024, 7, 3)
    opens = seed_30m(db, day)
    assert len(opens) == 7  # 09:30-13:00
    derive_rth(db, 1, "1h", since_ms=None)
    t = read_bars(db, 1, "1h", TARGET)
    assert ts_list(t) == [ny_ms(day, 9, 30) + i * 3_600_000 for i in range(4)]
    assert t.column("volume").to_pylist()[-1] == 70.0  # 12:30 partial = one 30m bar


def test_4h_normal_day(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    seed_30m(db, day)
    derive_rth(db, 1, "4h", since_ms=None)
    t = read_bars(db, 1, "4h", TARGET)
    assert ts_list(t) == [ny_ms(day, 9, 30), ny_ms(day, 13, 30)]
    vols = [10.0 * (i + 1) for i in range(13)]
    assert t.column("volume").to_pylist() == [sum(vols[:8]), sum(vols[8:])]


def test_4h_early_close(db: MarketDB) -> None:
    day = date(2024, 7, 3)
    seed_30m(db, day)
    derive_rth(db, 1, "4h", since_ms=None)
    assert ts_list(read_bars(db, 1, "4h", TARGET)) == [ny_ms(day, 9, 30)]


def test_missing_30m_skips_only_its_bucket(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    seed_30m(db, day, skip=(3,))  # 11:00 sits in the 10:30 bucket
    derive_rth(db, 1, "1h", since_ms=None)
    got = ts_list(read_bars(db, 1, "1h", TARGET))
    assert ny_ms(day, 10, 30) not in got
    assert len(got) == 6


def test_extended_hours_excluded(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    seed_30m(db, day, extended=True)
    derive_rth(db, 1, "1h", since_ms=None)
    t = read_bars(db, 1, "1h", TARGET)
    assert t.num_rows == 7
    assert max(t.column("high").to_pylist()) < 1e5
    assert sum(t.column("volume").to_pylist()) == sum(10.0 * (i + 1) for i in range(13))


def test_since_rederivation_idempotent(db: MarketDB) -> None:
    d1, d2 = date(2024, 7, 1), date(2024, 7, 2)
    seed_30m(db, d1)
    seed_30m(db, d2)
    assert derive_rth(db, 1, "1h", since_ms=None).inserted == 14
    again = derive_rth(db, 1, "1h", since_ms=ny_ms(d2, 12, 0))
    assert (again.inserted, again.updated) == (0, 0)
    assert again.unchanged == 7  # whole NY day rebuilt, nothing earlier touched
    full = derive_rth(db, 1, "1h", since_ms=None)
    assert (full.inserted, full.updated) == (0, 0)


def test_new_data_fills_partial_bucket(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    seed_30m(db, day, skip=(12,))
    assert derive_rth(db, 1, "1h", since_ms=None).inserted == 6
    seed_30m(db, day)
    assert derive_rth(db, 1, "1h", since_ms=ny_ms(day, 0, 0)).inserted == 1


def test_coverage_derived_from(db: MarketDB) -> None:
    seed_30m(db, date(2024, 7, 1))
    derive_rth(db, 1, "1h", since_ms=None)
    cov = next(c for c in CoverageRepo(db).get(1) if c.timeframe == "1h")
    assert cov.source == TARGET
    assert cov.derived_from == SRC
    assert cov.bar_count == 7
    assert (cov.volume_scope, cov.turnover_kind) == ("consolidated", "reported")


def test_vwap_weighting_and_sums(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    seed_30m(db, day)
    derive_rth(db, 1, "1h", since_ms=None)
    first = derived(db, "1h")[0]
    # 09:30 and 10:00 bars: vwap 100 (v10) and 101 (v20)
    assert first["vwap"] == pytest.approx((100 * 10 + 101 * 20) / 30)
    assert first["turnover"] == 3000.0
    assert first["trade_count"] == 3
    assert first["high"] == 111.0
    assert first["low"] == 89.0


def test_missing_vwap_gives_null_vwap(db: MarketDB) -> None:
    seed_30m(db, date(2024, 7, 1), vwap=False)
    derive_rth(db, 1, "1h", since_ms=None)
    assert derived(db, "1h")[0]["vwap"] is None


def test_no_primary_30m_is_a_noop(db: MarketDB) -> None:
    r = derive_rth(db, 1, "1h", since_ms=None)
    assert (r.inserted, r.updated, r.unchanged) == (0, 0, 0)
    assert CoverageRepo(db).get(1) == []


def test_multi_chunk_history(db: MarketDB) -> None:
    d1 = date(2023, 1, 4)
    d2 = d1 + timedelta(days=400)
    while not SessionCalendar.get().is_session_day(d2):
        d2 += timedelta(days=1)
    seed_30m(db, d1)
    seed_30m(db, d2)
    assert derive_rth(db, 1, "1h", since_ms=None).inserted == 14


# -- quality flags carried onto derived bars ----------------------------------------------


def derived_issues(db: MarketDB, tf: str = "1h") -> list[tuple[int, str, str]]:
    with db.cursor() as cur:
        rows = cur.execute(
            "SELECT epoch_ms(ts_start), kind, detail FROM data_issues "
            "WHERE instrument_id = 1 AND timeframe = ? AND source = ? ORDER BY ts_start, kind",
            [tf, TARGET],
        ).fetchall()
    return [(int(a), str(k), str(d)) for a, k, d in rows]


def test_flagged_30m_inputs_flag_their_derived_bar(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    seed_30m(db, day, extended=True)
    at = lambda hh, mm: ny_ms(day, hh, mm)  # noqa: E731
    record_issues(db, 1, "30m", SRC, [
        Issue("outlier", at(10, 0), at(10, 0), "big move"),           # in the 09:30 bucket
        Issue("zero_volume", at(13, 0), at(13, 30), "no volume"),     # 12:30 and 13:30 buckets
        Issue("gap", at(11, 0), at(11, 0), "missing"),                # gaps are not carried
        Issue("ohlc_invalid", at(16, 0), at(16, 0), "post-market"),   # not an input of any bar
    ])  # fmt: skip
    derive_rth(db, 1, "1h", since_ms=None)
    detail = "Built from a flagged 30m bar."
    assert derived_issues(db) == [
        (at(9, 30), "outlier", detail),
        (at(12, 30), "zero_volume", detail),
        (at(13, 30), "zero_volume", detail),
    ]
    derive_rth(db, 1, "1h", since_ms=None)  # idempotent
    assert len(derived_issues(db)) == 3
    derive_rth(db, 1, "4h", since_ms=None)
    assert [(t, k) for t, k, _ in derived_issues(db, "4h")] == [
        (at(9, 30), "outlier"),
        (at(9, 30), "zero_volume"),
        (at(13, 30), "zero_volume"),
    ]


def test_derived_revisions_are_recorded(db: MarketDB) -> None:
    day = date(2024, 7, 1)
    opens = seed_30m(db, day)
    derive_rth(db, 1, "1h", since_ms=None)
    assert derived_issues(db) == []
    changed = read_bars(db, 1, "30m", SRC).slice(2, 1).to_pylist()[0]  # 10:30
    changed["volume"] = 9999.0  # the bucket's volume changes with it
    merge_bars(db, 1, "30m", SRC, page([changed | {"ts": opens[2]}]))
    r = derive_rth(db, 1, "1h", since_ms=None)
    assert r.revised_ts == [ny_ms(day, 10, 30)]
    assert [(t, k) for t, k, _ in derived_issues(db)] == [(ny_ms(day, 10, 30), "revised")]


def test_coverage_vanishing_midway_is_not_an_error(
    db: MarketDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The primary is read, then its coverage is gone (the instrument was deleted)."""
    monkeypatch.setattr(CoverageRepo, "primary_source", lambda self, iid, tf: SRC)
    assert derive_rth(db, 1, "1h", since_ms=None).inserted == 0
