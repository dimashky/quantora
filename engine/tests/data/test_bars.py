import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from quantora_engine.core.errors import NotFound
from quantora_engine.data import bars as bars_mod
from quantora_engine.data.bars import BAR_SCHEMA, MergeResult, merge_bars, read_bars
from quantora_engine.data.coverage import CoverageRepo
from quantora_engine.data.quality import Issue, record_issues
from quantora_engine.store.duckdb import DEFAULT_MIGRATIONS, MarketDB

T0 = 1_700_000_000_000
MIN = 60_000


def make_db(root: Path) -> MarketDB:
    """A market database holding instruments 1 and 2 (bars are only stored for known ones)."""
    db = MarketDB.open(root / "market.duckdb", root / "tmp", DEFAULT_MIGRATIONS)
    db.write(
        lambda cur: cur.execute(
            "INSERT INTO instruments (id, symbol, asset_class, provider, provider_symbol) VALUES "
            "(1, 'AAPL', 'equity', 'alpaca', 'AAPL'), (2, 'MSFT', 'equity', 'alpaca', 'MSFT')"
        )
    )
    return db


@pytest.fixture
def db(tmp_path: Path) -> Iterator[MarketDB]:
    d = make_db(tmp_path)
    yield d
    d.close()


def page(rows: list[dict[str, object]]) -> pa.Table:
    """rows: dicts with ts (epoch ms) and any BAR_SCHEMA fields; sensible defaults for the rest."""
    full = []
    for r in rows:
        base: dict[str, object] = {
            "open": 10.0, "high": 12.0, "low": 9.0, "close": 11.0, "volume": 100.0,
            "turnover": None, "trade_count": None, "vwap": None, "session": "regular",
        }  # fmt: skip
        full.append({**base, **r})
    arrays = {n: [r.get(n) for r in full] for n in BAR_SCHEMA.names}
    return pa.table(arrays, schema=BAR_SCHEMA)


def bars(n: int, **kw: object) -> pa.Table:
    return page([{"ts": T0 + i * MIN, "close": 10.0 + i, **kw} for i in range(n)])


def ts_list(t: pa.Table) -> list[int]:
    return t.column("ts").cast(pa.int64()).to_pylist()


def dump(db: MarketDB, inst: int = 1, tf: str = "1m", source: str = "alpaca") -> pa.Table:
    return read_bars(db, inst, tf, source)


def test_in_batch_duplicate_keeps_last(db: MarketDB) -> None:
    p = page([{"ts": T0, "close": 1.0}, {"ts": T0 + MIN, "close": 5.0}, {"ts": T0, "close": 2.0}])
    r = merge_bars(db, 1, "1m", "alpaca", p)
    assert (r.inserted, r.updated, r.unchanged) == (2, 0, 0)
    out = dump(db)
    assert ts_list(out) == [T0, T0 + MIN]
    assert out.column("close").to_pylist() == [2.0, 5.0]


def test_revision_detected(db: MarketDB) -> None:
    merge_bars(db, 1, "1m", "alpaca", bars(3))
    changed = page([{"ts": T0 + MIN, "close": 99.0}])
    r = merge_bars(db, 1, "1m", "alpaca", changed)
    assert r == MergeResult(0, 1, 0, [T0 + MIN])
    assert dump(db).column("close").to_pylist() == [10.0, 99.0, 12.0]


def test_trade_count_change_is_updated_not_revised(db: MarketDB) -> None:
    merge_bars(db, 1, "1m", "alpaca", bars(2, trade_count=5))
    r = merge_bars(db, 1, "1m", "alpaca", bars(2, trade_count=6))
    assert (r.inserted, r.updated, r.unchanged, r.revised_ts) == (0, 2, 0, [])
    assert dump(db).column("trade_count").to_pylist() == [6, 6]


def test_sources_isolated(db: MarketDB) -> None:
    merge_bars(db, 1, "1m", "alpaca", bars(5))
    before = dump(db)
    r = merge_bars(db, 1, "1m", "import:a.csv", bars(5, close=500.0))
    assert r.inserted == 5 and r.updated == 0
    assert dump(db).equals(before)
    assert set(dump(db, source="import:a.csv").column("close").to_pylist()) == {500.0}
    assert read_bars(db, 1, "1m", "other").num_rows == 0
    assert read_bars(db, 2, "1m", "alpaca").num_rows == 0
    assert read_bars(db, 1, "5m", "alpaca").num_rows == 0


def test_read_windows(db: MarketDB) -> None:
    p = bars(100)
    merge_bars(db, 1, "1m", "alpaca", p)
    ts = ts_list(p)
    assert ts_list(read_bars(db, 1, "1m", "alpaca", before=ts[50], limit=10)) == ts[40:50]
    assert ts_list(read_bars(db, 1, "1m", "alpaca", after=ts[50], limit=10)) == ts[51:61]
    assert ts_list(read_bars(db, 1, "1m", "alpaca", limit=7)) == ts[93:]
    with pytest.raises(ValueError):
        read_bars(db, 1, "1m", "alpaca", before=ts[50], after=ts[10])


def test_start_end_inclusive(db: MarketDB) -> None:
    p = bars(20)
    merge_bars(db, 1, "1m", "alpaca", p)
    ts = ts_list(p)
    got = read_bars(db, 1, "1m", "alpaca", start=ts[5], end=ts[9])
    assert ts_list(got) == ts[5:10]
    with pytest.raises(ValueError):
        read_bars(db, 1, "1m", "alpaca", start=ts[5])
    with pytest.raises(ValueError):
        read_bars(db, 1, "1m", "alpaca", end=ts[5])
    with pytest.raises(ValueError):
        read_bars(db, 1, "1m", "alpaca", start=ts[9], end=ts[5])
    with pytest.raises(ValueError):
        read_bars(db, 1, "1m", "alpaca", start=ts[1], end=ts[5], before=ts[7])


def test_window_over_limit_returns_first_n(db: MarketDB) -> None:
    p = bars(20)
    merge_bars(db, 1, "1m", "alpaca", p)
    ts = ts_list(p)
    got = read_bars(db, 1, "1m", "alpaca", start=ts[2], end=ts[17], limit=5)
    assert ts_list(got) == ts[2:7]


def test_failed_merge_raises_original_error_and_writes_nothing(
    db: MarketDB, monkeypatch: pytest.MonkeyPatch
) -> None:
    merge_bars(db, 1, "1m", "alpaca", bars(2))
    before = dump(db)
    monkeypatch.setattr(bars_mod, "_VALUE_COLS", ("open", "no_such_column"))
    with pytest.raises(duckdb.BinderException):
        merge_bars(db, 1, "1m", "alpaca", bars(5, close=77.0))
    monkeypatch.undo()
    assert dump(db).equals(before)
    assert merge_bars(db, 1, "1m", "alpaca", bars(5)).inserted == 3  # db still usable


def test_limit_clamped(db: MarketDB) -> None:
    merge_bars(db, 1, "1m", "alpaca", bars(5))
    assert read_bars(db, 1, "1m", "alpaca", limit=0).num_rows == 1
    assert read_bars(db, 1, "1m", "alpaca", limit=10**9).num_rows == 5


def test_millisecond_precision_round_trip(db: MarketDB) -> None:
    odd = T0 + 123
    merge_bars(db, 1, "1m", "alpaca", page([{"ts": odd - 1}, {"ts": odd}, {"ts": odd + 1}]))
    out = read_bars(db, 1, "1m", "alpaca", start=odd, end=odd)
    assert ts_list(out) == [odd]
    assert ts_list(read_bars(db, 1, "1m", "alpaca", before=odd)) == [odd - 1]
    assert ts_list(read_bars(db, 1, "1m", "alpaca", after=odd)) == [odd + 1]
    r = merge_bars(db, 1, "1m", "alpaca", page([{"ts": odd, "close": 3.0}]))
    assert r.revised_ts == [odd]


def test_output_schema_exact(db: MarketDB) -> None:
    merge_bars(db, 1, "1m", "alpaca", bars(2))
    assert read_bars(db, 1, "1m", "alpaca").schema == BAR_SCHEMA


def test_null_in_required_column_raises(db: MarketDB) -> None:
    p = page([{"ts": T0}])
    bad = p.set_column(
        p.schema.get_field_index("close"), BAR_SCHEMA.field("close"), pa.array([None], pa.float64())
    )
    with pytest.raises(ValueError, match="close"):
        merge_bars(db, 1, "1m", "alpaca", bad)
    with pytest.raises(ValueError, match="session"):
        merge_bars(db, 1, "1m", "alpaca", p.drop_columns(["session"]))
    assert read_bars(db, 1, "1m", "alpaca").num_rows == 0


def test_empty_page_noop(db: MarketDB) -> None:
    assert merge_bars(db, 1, "1m", "alpaca", bars(0)) == MergeResult(0, 0, 0, [])


def test_sessions_regular_keeps_na(db: MarketDB) -> None:
    p = page(
        [
            {"ts": T0, "session": "pre"},
            {"ts": T0 + MIN, "session": "regular"},
            {"ts": T0 + 2 * MIN, "session": "na"},
            {"ts": T0 + 3 * MIN, "session": "post"},
        ]
    )
    merge_bars(db, 1, "1m", "alpaca", p)
    reg = read_bars(db, 1, "1m", "alpaca", sessions="regular")
    assert reg.column("session").to_pylist() == ["regular", "na"]
    assert read_bars(db, 1, "1m", "alpaca", sessions="all").num_rows == 4


def test_large_page_idempotent(db: MarketDB) -> None:
    p = page([{"ts": T0 + i * MIN, "close": float(i)} for i in range(100_000)])
    assert merge_bars(db, 1, "1m", "alpaca", p).inserted == 100_000
    again = merge_bars(db, 1, "1m", "alpaca", p)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 100_000)


# --- property tests --------------------------------------------------------------------

price = st.sampled_from([1.0, 2.0, 2.5, 3.0])  # small set: equal prices are common
row = st.fixed_dictionaries(
    {
        "ts": st.integers(0, 15).map(lambda i: T0 + i * MIN),
        "open": price, "high": price, "low": price, "close": price,
        "volume": st.sampled_from([0.0, 10.0, 20.0]),
        "turnover": st.one_of(st.none(), st.sampled_from([5.0, 50.0])),
        "vwap": st.one_of(st.none(), price),
        "trade_count": st.one_of(st.none(), st.integers(0, 3)),
        "session": st.sampled_from(["regular", "pre", "post", "na"]),
    }
)  # fmt: skip
pages = st.lists(row, max_size=25)
prop = settings(max_examples=50, deadline=None)


def fresh_db() -> tuple[MarketDB, Path]:
    root = Path(tempfile.mkdtemp(prefix="bars-prop-"))
    return make_db(root), root


@prop
@given(rows=pages)
def test_merge_idempotent(rows: list[dict[str, object]]) -> None:
    db, root = fresh_db()
    try:
        p = page(rows)
        merge_bars(db, 1, "1m", "s", p)
        once = read_bars(db, 1, "1m", "s")
        r = merge_bars(db, 1, "1m", "s", p)
        assert (r.inserted, r.updated, r.revised_ts) == (0, 0, [])
        assert read_bars(db, 1, "1m", "s").equals(once)
    finally:
        db.close()
        shutil.rmtree(root, ignore_errors=True)


@prop
@given(a=pages, b=pages)
def test_merge_last_write_wins(a: list[dict[str, object]], b: list[dict[str, object]]) -> None:
    db, root = fresh_db()
    try:
        merge_bars(db, 1, "1m", "s", page(a))
        merge_bars(db, 1, "1m", "s", page(b))
        model: dict[object, dict[str, object]] = {}
        for r in [*a, *b]:
            model[r["ts"]] = r
        expected = page([model[k] for k in sorted(model)])  # type: ignore[type-var]
        assert read_bars(db, 1, "1m", "s").equals(expected)
    finally:
        db.close()
        shutil.rmtree(root, ignore_errors=True)


# --- coverage --------------------------------------------------------------------------


def test_coverage_after_merge(db: MarketDB) -> None:
    repo = CoverageRepo(db)
    p = bars(10)
    merge_bars(db, 1, "1m", "alpaca", p)
    repo.upsert_from_bars(1, "1m", "alpaca", volume_scope="consolidated", turnover_kind="none")
    [c] = repo.get(1)
    ts = ts_list(p)
    assert (c.start_ts, c.end_ts, c.bar_count) == (ts[0], ts[-1], 10)
    assert c.is_primary and c.volume_scope == "consolidated" and c.last_synced_at is None
    merge_bars(db, 1, "1m", "alpaca", bars(12))
    repo.upsert_from_bars(1, "1m", "alpaca", volume_scope="consolidated", turnover_kind="none")
    [c] = repo.get(1)
    assert (c.end_ts, c.bar_count) == (T0 + 11 * MIN, 12)


def test_primary_unique(db: MarketDB) -> None:
    repo = CoverageRepo(db)
    for src in ("alpaca", "import:a.csv"):
        merge_bars(db, 1, "1m", src, bars(3))
        repo.upsert_from_bars(1, "1m", src, volume_scope="unknown", turnover_kind="none")
    assert repo.primary_source(1, "1m") == "alpaca"  # first one wins
    repo.set_primary(1, "1m", "import:a.csv")
    assert repo.primary_source(1, "1m") == "import:a.csv"
    assert sum(c.is_primary for c in repo.get(1)) == 1
    # a re-upsert keeps the flag
    repo.upsert_from_bars(1, "1m", "alpaca", volume_scope="unknown", turnover_kind="none")
    assert repo.primary_source(1, "1m") == "import:a.csv"
    assert repo.primary_source(1, "1d") is None


def test_set_primary_missing_dataset(db: MarketDB) -> None:
    with pytest.raises(NotFound):
        CoverageRepo(db).set_primary(1, "1m", "nope")


def test_mark_synced_and_notes_keep_primary(db: MarketDB) -> None:
    repo = CoverageRepo(db)
    merge_bars(db, 1, "1d", "alpaca", bars(2))
    repo.upsert_from_bars(1, "1d", "alpaca", volume_scope="consolidated", turnover_kind="none")
    repo.mark_synced(1, "1d", "alpaca", error="boom")
    repo.set_notes(1, "1d", "alpaca", "splits_unavailable")
    repo.upsert_from_bars(1, "1d", "alpaca", volume_scope="consolidated", turnover_kind="none")
    [c] = repo.get(1)
    assert c.last_error == "boom" and c.notes == "splits_unavailable"
    assert c.last_synced_at is not None and c.is_primary
    repo.mark_synced(1, "1d", "alpaca")
    assert repo.get(1)[0].last_error is None
    with pytest.raises(NotFound):
        repo.mark_synced(1, "1d", "nope")


def test_writes_for_an_unknown_instrument_are_refused(db: MarketDB) -> None:
    """A task still running after its instrument was deleted can't recreate its data."""
    with pytest.raises(NotFound) as info:
        merge_bars(db, 99, "1m", "alpaca", bars(3))
    assert info.value.code == "instruments.not_found"
    with pytest.raises(NotFound):
        record_issues(db, 99, "1m", "alpaca", [Issue("outlier", T0, T0, "x")])
    with pytest.raises(NotFound):
        CoverageRepo(db).upsert_from_bars(
            99, "1m", "alpaca", volume_scope="consolidated", turnover_kind="none"
        )
    with db.cursor() as cur:
        for table in ("bars", "data_issues", "coverage"):
            row = cur.execute(f"SELECT count(*) FROM {table} WHERE instrument_id = 99").fetchone()
            assert row == (0,), table
