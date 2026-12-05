import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pyarrow as pa
import pytest

from quantora_engine.data.bars import merge_bars, read_bars
from quantora_engine.store.duckdb import MarketDB
from tests.data.test_bars import make_db, page


@pytest.fixture
def db(tmp_path: Path) -> Iterator[MarketDB]:
    d = make_db(tmp_path)
    yield d
    d.close()


def ms(y: int, m: int, d: int, h: int = 14, mi: int = 30) -> int:
    """UTC epoch ms; 14:30 UTC is the 09:30 ET open (winter) / 10:30 ET (summer), same NY date."""
    return int(datetime(y, m, d, h, mi, tzinfo=UTC).timestamp() * 1000)


def add_split(
    db: MarketDB, ex: date, ratio: float | None, source: str = "alpaca", inst: int = 1
) -> None:
    def work(conn: object) -> None:
        conn.execute(  # type: ignore[attr-defined]
            "INSERT INTO corporate_actions VALUES (?, ?, 'split', ?, NULL, ?)",
            [inst, ex, ratio, source],
        )

    db.write(work)  # type: ignore[arg-type]


def seed(db: MarketDB, days: list[tuple[int, int, int]], source: str = "alpaca") -> None:
    base = {"open": 400.0, "high": 410.0, "low": 390.0, "close": 400.0, "volume": 10.0,
            "vwap": 401.0, "turnover": 4000.0, "trade_count": 7}  # fmt: skip
    rows = [{"ts": ms(*d), **base} for d in days]
    merge_bars(db, 1, "1d", source, page(rows))


AAPL = [(2020, 8, 27), (2020, 8, 28), (2020, 8, 31), (2020, 9, 1)]


def closes(t: pa.Table) -> list[float]:
    return t.column("close").to_pylist()


def test_aapl_split_2020(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), 4.0)
    t = read_bars(db, 1, "1d", "alpaca", adjust="split")
    assert closes(t) == [100.0, 100.0, 400.0, 400.0]
    assert t.column("volume").to_pylist() == [40.0, 40.0, 10.0, 10.0]
    assert t.column("open").to_pylist()[0] == 100.0
    assert t.column("vwap").to_pylist()[0] == 401.0 / 4
    assert t.column("turnover").to_pylist() == [4000.0] * 4
    assert t.column("trade_count").to_pylist() == [7] * 4
    assert t.schema == read_bars(db, 1, "1d", "alpaca").schema


def test_raw_is_untouched_by_splits(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), 4.0)
    assert closes(read_bars(db, 1, "1d", "alpaca")) == [400.0] * 4


def test_reverse_split(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), 0.1)
    t = read_bars(db, 1, "1d", "alpaca", adjust="split")
    assert closes(t)[:2] == pytest.approx([4000.0, 4000.0])
    assert t.column("volume").to_pylist()[:2] == pytest.approx([1.0, 1.0])
    assert closes(t)[2:] == [400.0, 400.0]


def test_two_splits_compound(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 28), 2.0)
    add_split(db, date(2020, 9, 1), 3.0)
    t = read_bars(db, 1, "1d", "alpaca", adjust="split")
    assert closes(t) == pytest.approx([400 / 6, 400 / 3, 400 / 3, 400.0])
    assert t.column("volume").to_pylist() == pytest.approx([60.0, 30.0, 30.0, 10.0])


def test_duplicate_split_counted_once(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), 4.0, "alpaca")
    add_split(db, date(2020, 8, 31), 4.0, "binance")
    assert closes(read_bars(db, 1, "1d", "alpaca", adjust="split"))[0] == 100.0


def test_duplicate_prefers_dataset_provider(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), 2.0, "aaa")
    add_split(db, date(2020, 8, 31), 4.0, "alpaca")
    assert closes(read_bars(db, 1, "1d", "alpaca", adjust="split"))[0] == 100.0


def test_null_and_bad_ratio_ignored(db: MarketDB, caplog: pytest.LogCaptureFixture) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), None)
    add_split(db, date(2020, 8, 28), 0.0, "other")
    with caplog.at_level(logging.WARNING):
        t = read_bars(db, 1, "1d", "alpaca", adjust="split")
    assert closes(t) == [400.0] * 4
    assert "unusable ratio" in caplog.text


def test_windows_and_limit(db: MarketDB) -> None:
    seed(db, AAPL)
    add_split(db, date(2020, 8, 31), 4.0)
    t = read_bars(db, 1, "1d", "alpaca", after=ms(2020, 8, 27), limit=2, adjust="split")
    assert t.num_rows == 2
    assert closes(t) == [100.0, 400.0]
    latest = read_bars(db, 1, "1d", "alpaca", limit=2, adjust="split")
    assert closes(latest) == [400.0, 400.0]
    win = read_bars(
        db, 1, "1d", "alpaca", start=ms(2020, 8, 28), end=ms(2020, 8, 31), adjust="split"
    )
    assert closes(win) == [100.0, 400.0]
    before = read_bars(db, 1, "1d", "alpaca", before=ms(2020, 8, 31), adjust="split")
    assert closes(before) == [100.0, 100.0]


def test_crypto_equals_raw(db: MarketDB) -> None:
    seed(db, AAPL, source="binance")
    raw = read_bars(db, 1, "1d", "binance")
    assert read_bars(db, 1, "1d", "binance", adjust="split").equals(raw)
    add_split(db, date(2020, 8, 31), 4.0, "alpaca", inst=2)  # other instrument
    assert read_bars(db, 1, "1d", "binance", adjust="split").equals(raw)
