import random

from quantora_engine.analysis.chunks import (
    CHUNK_BARS,
    chunk_span_ms,
    chunk_start_for,
    chunk_starts,
)
from quantora_engine.data.providers.base import TF_MS

YEAR_MS = 365 * 86_400_000


def test_span_is_bars_times_timeframe() -> None:
    for tf, ms in TF_MS.items():
        assert chunk_span_ms(tf) == CHUNK_BARS * ms
    assert chunk_span_ms("1M") == 4096 * 28 * 86_400_000


def test_chunk_start_aligned_and_monotonic() -> None:
    rng = random.Random(7)
    for tf in TF_MS:
        span = chunk_span_ms(tf)
        ts = sorted(rng.randrange(0, 60 * YEAR_MS) for _ in range(200))
        starts = [chunk_start_for(t, tf) for t in ts]
        for t, s in zip(ts, starts, strict=True):
            assert s % span == 0
            assert s <= t < s + span
        assert starts == sorted(starts)


def test_chunk_start_boundaries() -> None:
    span = chunk_span_ms("1h")
    assert chunk_start_for(0, "1h") == 0
    assert chunk_start_for(span - 1, "1h") == 0
    assert chunk_start_for(span, "1h") == span


def test_chunk_starts_cover_range_without_gaps() -> None:
    rng = random.Random(11)
    for tf in TF_MS:
        span = chunk_span_ms(tf)
        for _ in range(50):
            a = rng.randrange(0, 40 * YEAR_MS)
            b = a + rng.randrange(0, 30 * YEAR_MS)
            starts = chunk_starts(a, b, tf)
            assert starts[0] <= a < starts[0] + span
            assert starts[-1] <= b < starts[-1] + span
            assert all(y - x == span for x, y in zip(starts, starts[1:], strict=False))
            assert len(starts) < 10_000  # finite for 1W and 1M too


def test_chunk_starts_single_point_and_empty() -> None:
    assert chunk_starts(5, 5, "1D") == [0]
    assert chunk_starts(10, 5, "1D") == []


def test_prepend_does_not_move_boundaries() -> None:
    for tf in TF_MS:
        span = chunk_span_ms(tf)
        t0, t1 = 3 * span + 17, 9 * span + 5
        base = chunk_starts(t0, t1, tf)
        for k in (1, 2, 5):
            longer = chunk_starts(t0 - k * span, t1, tf)
            assert longer[len(longer) - len(base) :] == base
