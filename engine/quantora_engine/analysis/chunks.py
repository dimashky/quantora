"""Epoch-aligned chunk spans for the analysis cache.

Boundaries are multiples of the span, not bar indices, so prepending older bars never moves them.
"""

from quantora_engine.data.providers.base import TF_MS

CHUNK_BARS = 4096


def chunk_span_ms(tf: str) -> int:
    """Width of one chunk. Monthly bars use the nominal 28-day month of TF_MS."""
    return CHUNK_BARS * TF_MS[tf]


def chunk_start_for(ts_ms: int, tf: str) -> int:
    span = chunk_span_ms(tf)
    return ts_ms - ts_ms % span


def chunk_starts(first_ts: int, last_ts: int, tf: str) -> list[int]:
    """Starts of every chunk touching [first_ts, last_ts]; empty when the range is reversed."""
    if last_ts < first_ts:
        return []
    span = chunk_span_ms(tf)
    return list(range(chunk_start_for(first_ts, tf), chunk_start_for(last_ts, tf) + 1, span))
