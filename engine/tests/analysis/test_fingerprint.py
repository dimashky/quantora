"""Input fingerprints: what changes the hash of a chunk span, and what must not."""

from datetime import UTC, date, datetime

import pyarrow as pa
import pytest

from quantora_engine.analysis import chunks
from quantora_engine.analysis import fingerprint as fp
from quantora_engine.analysis.chunks import chunk_start_for, chunk_starts
from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION
from tests.api.seed import DAY, HOUR, T0, add_instrument, seed_bars

CHUNK = 8  # bars per chunk in these tests, so a few dozen bars make several spans


@pytest.fixture(autouse=True)
def _small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", CHUNK)


def hashes(
    ctx: EngineContext,
    iid: int,
    starts: list[int],
    *,
    tf: str = "1h",
    source: str = "alpaca",
    adjust: str = "split",
    sessions: str = "all",
) -> dict[int, tuple[int, int]]:
    return fp.input_hashes(ctx.market_db, iid, tf, source, adjust, sessions, starts)


def revise(ctx: EngineContext, iid: int, tf: str, ts: int, close: float) -> None:
    page = pa.table(
        {
            "ts": pa.array([ts], pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [close],
            "high": [close + 1],
            "low": [close - 1],
            "close": [close],
            "volume": [1000.0],
            "session": ["regular"],
        }
    )
    merge_bars(ctx.market_db, iid, tf, "alpaca", page)


def add_issue(ctx: EngineContext, iid: int, tf: str, kind: str, lo: int, hi: int) -> None:
    def work(conn: object) -> None:
        conn.execute(  # type: ignore[attr-defined]
            "INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end, kind) "
            "VALUES (?, ?, 'alpaca', make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, "
            "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, ?)",
            [iid, tf, lo, hi, kind],
        )

    ctx.market_db.write(work)  # type: ignore[arg-type]


def add_split(ctx: EngineContext, iid: int, ex: date, ratio: float) -> None:
    def work(conn: object) -> None:
        conn.execute(  # type: ignore[attr-defined]
            "INSERT INTO corporate_actions VALUES (?, ?, 'split', ?, NULL, 'alpaca')",
            [iid, ex, ratio],
        )

    ctx.market_db.write(work)  # type: ignore[arg-type]


def changed(a: dict[int, tuple[int, int]], b: dict[int, tuple[int, int]]) -> set[int]:
    assert a.keys() == b.keys()
    return {s for s in a if a[s] != b[s]}


def test_counts_bars_and_empty_span_is_fixed(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 30)
    starts = chunk_starts(ts[0], ts[-1] + 20 * HOUR, "1h")
    h = hashes(ctx, iid, starts)
    assert list(h) == starts
    assert sum(n for _, n in h.values()) == 30
    empty = [s for s in starts if h[s][1] == 0]
    assert empty  # the spans after the last bar
    assert {h[s][0] for s in empty} == {fp.EMPTY_INPUT_HASH}
    assert all(h[s][0] != fp.EMPTY_INPUT_HASH for s in starts if h[s][1])
    assert hashes(ctx, iid, []) == {}


def test_new_bar_changes_only_last_span(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 30)
    new_ts = ts[-1] + HOUR
    starts = chunk_starts(ts[0], new_ts, "1h")
    before = hashes(ctx, iid, starts)
    seed_bars(ctx, iid, "1h", "alpaca", 1, t0=new_ts, base=500.0)
    after = hashes(ctx, iid, starts)
    assert changed(before, after) == {chunk_start_for(new_ts, "1h")}


def test_revised_bar_changes_its_span(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 40)
    starts = chunk_starts(ts[0], ts[-1], "1h")
    before = hashes(ctx, iid, starts)
    revise(ctx, iid, "1h", ts[17], 999.0)
    after = hashes(ctx, iid, starts)
    assert changed(before, after) == {chunk_start_for(ts[17], "1h")}
    assert after[chunk_start_for(ts[17], "1h")][1] == before[chunk_start_for(ts[17], "1h")][1]


def test_split_added_changes_earlier_spans(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    # Daily bars at 05:00 UTC (00:00 New York), 40 days, 8 days per span.
    t0 = int(datetime(2023, 3, 1, 5, tzinfo=UTC).timestamp() * 1000)
    ts = seed_bars(ctx, iid, "1D", "alpaca", 40, step=DAY, t0=t0)
    starts = chunk_starts(ts[0], ts[-1], "1D")
    before = hashes(ctx, iid, starts, tf="1D")
    raw_before = hashes(ctx, iid, starts, tf="1D", adjust="raw")
    ex_ts = ts[30]
    add_split(ctx, iid, datetime.fromtimestamp(ex_ts / 1000, UTC).date(), 4.0)
    after = hashes(ctx, iid, starts, tf="1D")
    # Every span holding a bar dated before the ex-date has new adjusted values.
    expect = {chunk_start_for(t, "1D") for t in ts if t < ex_ts}
    assert changed(before, after) == expect
    assert any(s not in expect for s in starts)  # and the later spans kept their hash
    assert hashes(ctx, iid, starts, tf="1D", adjust="raw") == raw_before


def test_issue_change_changes_span(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 40)
    starts = chunk_starts(ts[0], ts[-1], "1h")
    before = hashes(ctx, iid, starts)
    # A validation re-run flags an outlier: only the span holding it changes.
    add_issue(ctx, iid, "1h", "outlier", ts[21], ts[21])
    after = hashes(ctx, iid, starts)
    assert changed(before, after) == {chunk_start_for(ts[21], "1h")}
    # An issue range covering two spans changes both.
    add_issue(ctx, iid, "1h", "missing_volume", ts[2], ts[12])
    again = hashes(ctx, iid, starts)
    assert changed(after, again) == {chunk_start_for(ts[2], "1h"), chunk_start_for(ts[12], "1h")}
    # An issue of another dataset (another timeframe) changes nothing here.
    add_issue(ctx, iid, "1D", "outlier", ts[30], ts[30])
    assert hashes(ctx, iid, starts) == again


def test_source_adjust_sessions_are_part_of_the_key(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    other = add_instrument(ctx, "BBB")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 20)
    seed_bars(ctx, iid, "1h", "import:a.csv", 20)
    seed_bars(ctx, other, "1h", "alpaca", 20)
    seed_bars(ctx, iid, "4h", "alpaca", 20)  # same rows, another timeframe
    s = chunk_start_for(ts[0], "1h")
    variants = [
        hashes(ctx, iid, [s])[s],
        hashes(ctx, iid, [s], source="import:a.csv")[s],
        hashes(ctx, iid, [s], adjust="raw")[s],  # no splits: same values, still another key
        hashes(ctx, iid, [s], sessions="regular")[s],  # every bar is regular: same rows
        hashes(ctx, other, [s])[s],
        hashes(ctx, iid, [s], tf="4h")[s],
    ]
    assert all(n == variants[0][1] for _, n in variants[:5])
    assert len({h for h, _ in variants}) == len(variants)


def test_sessions_filter_drops_extended_bars(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 6)
    seed_bars(ctx, iid, "1h", "alpaca", 2, t0=ts[-1] + HOUR, session="post")
    s = chunk_start_for(ts[0], "1h")
    starts = chunk_starts(ts[0], ts[-1] + 2 * HOUR, "1h")
    regular = hashes(ctx, iid, starts, sessions="regular")
    every = hashes(ctx, iid, starts, sessions="all")
    assert sum(n for _, n in regular.values()) == 6
    assert sum(n for _, n in every.values()) == 8
    assert s in regular


def test_hash_is_stable_across_processes(ctx: EngineContext) -> None:
    # A literal: DuckDB's hash() has no per-process seed, so a restart must reproduce it.
    # (A DuckDB upgrade that changes hash() only costs one recompute; update the literal.)
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 5, t0=chunk_start_for(T0, "1h"))
    s = chunk_start_for(ts[0], "1h")
    assert hashes(ctx, iid, [s]) == {s: (STABLE_HASH, 5)}


STABLE_HASH = 16548010959266011810


def test_chain_key_is_a_fixed_64_bit_digest() -> None:
    k = fp.chain_key(fp.FIRST_LINK, 12345, "sma(n=50)", "1", 1)
    assert k == CHAIN_LITERAL
    assert 0 <= k < 2**64
    assert fp.chain_key(2**64 - 1, 2**64 - 1, "x", "1", 1) < 2**64
    others = {
        fp.chain_key(1, 12345, "sma(n=50)", "1", 1),
        fp.chain_key(fp.FIRST_LINK, 12346, "sma(n=50)", "1", 1),
        fp.chain_key(fp.FIRST_LINK, 12345, "sma(n=51)", "1", 1),
        fp.chain_key(fp.FIRST_LINK, 12345, "sma(n=50)", "2", 1),
        fp.chain_key(fp.FIRST_LINK, 12345, "sma(n=50)", "1", 2),
    }
    assert k not in others and len(others) == 5


CHAIN_LITERAL = 14044169481112694977


def test_state_digest_matches_stored_digest(ctx: EngineContext) -> None:
    state = {"tail_close": [1.5, 2.25, float("nan")], "n": 3}
    from quantora_engine.analysis.kernels.state import encode_state

    with ctx.market_db.cursor() as cur:
        row = cur.execute("SELECT md5(?)", [encode_state(state)]).fetchone()
    assert row is not None
    assert fp.state_digest(state) == fp.digest_from_md5(str(row[0]))
    assert fp.state_digest(None) == fp.FIRST_LINK


def test_versions() -> None:
    assert fp.ENGINE_VERSION == "3"
    assert CACHE_SCHEMA_VERSION >= 1


@pytest.mark.parametrize("adjust", ["raw", "split"])
@pytest.mark.parametrize("sessions", ["regular", "all"])
def test_page_hash_equals_span_hash(ctx: EngineContext, adjust: str, sessions: str) -> None:
    from quantora_engine.data.bars import read_bars

    iid = add_instrument(ctx, "AAA")
    t0 = int(datetime(2023, 3, 1, 5, tzinfo=UTC).timestamp() * 1000)
    ts = seed_bars(ctx, iid, "1h", "alpaca", 30, t0=t0)
    seed_bars(ctx, iid, "1h", "alpaca", 3, t0=ts[-1] + HOUR, session="post")
    add_split(ctx, iid, date(2023, 3, 2), 2.0)
    add_issue(ctx, iid, "1h", "missing_volume", ts[3], ts[20])
    span = chunks.chunk_span_ms("1h")
    starts = chunk_starts(ts[0], ts[-1] + 3 * HOUR + span, "1h")
    want = hashes(ctx, iid, starts, adjust=adjust, sessions=sessions)
    for s in starts:
        page = read_bars(
            ctx.market_db, iid, "1h", "alpaca", start=s, end=s + span - 1,
            sessions=sessions, adjust=adjust,  # type: ignore[arg-type]
        )  # fmt: skip
        got = fp.page_input_hash(ctx.market_db, page, iid, "1h", "alpaca", adjust, sessions, s)
        assert got == want[s]
    assert any(n == 0 for _, n in want.values())  # the empty-page case is covered too
