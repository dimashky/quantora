"""Input fingerprints of chunk spans and the chain keys that decide cache validity.

The input hash is computed inside DuckDB over exactly the rows the compute reads (the same
split-adjusted, sessions-filtered query as `read_bars`), xor-combined with the dataset's
data_issues rows overlapping the span, then bound to the dataset key. Bars never move to
Python just to be validated."""

import hashlib
import struct

import pyarrow as pa

from quantora_engine.analysis import chunks
from quantora_engine.analysis.kernels.state import State, encode_state
from quantora_engine.data.bars import _COLS, _adjusted_sql, _factor_intervals
from quantora_engine.store.duckdb import MarketDB

ENGINE_VERSION = "1"  # bump on any kernel or indicator definition change
FIRST_LINK = 0  # the "previous" link of the first chunk of a series
EMPTY_INPUT_HASH = 0  # a span without bars
_CHAIN_PERSON = b"quantora.chain"

_TS = "make_timestamp({}::BIGINT * 1000)::TIMESTAMPTZ"


def _bars_sql(sessions: str) -> str:
    where = (
        "instrument_id = $iid AND timeframe = $tf AND source = $src "
        f"AND ts >= {_TS.format('$lo')} AND ts <= {_TS.format('$hi')}"
    )
    if sessions == "regular":
        where += " AND session IN ('regular', 'na')"
    return f"SELECT {_COLS} FROM bars WHERE {where}"


_ROW_HASH = "bit_xor(hash(ts, open, high, low, close, volume, session))"
_ISSUES = """iss AS (
    SELECT s.cs, bit_xor(hash(i.kind, i.ts_start, i.ts_end)) AS hi
    FROM s JOIN data_issues i
      ON i.instrument_id = $iid AND i.timeframe = $tf AND i.source = $src
     AND i.ts_end >= make_timestamp(s.cs * 1000)::TIMESTAMPTZ
     AND i.ts_start <= make_timestamp((s.cs + $span::BIGINT - 1) * 1000)::TIMESTAMPTZ
    GROUP BY s.cs
)"""
# Every parameter is cast, so the combined hash never depends on how a value was bound.
_FINAL = """SELECT s.cs, coalesce(g.n, 0) AS n,
       CASE WHEN coalesce(g.n, 0) = 0 THEN 0::UBIGINT
            ELSE hash(g.hb, coalesce(iss.hi, 0::UBIGINT), g.n::BIGINT, $iid::BIGINT,
                      $tf::VARCHAR, $src::VARCHAR, $adjust::VARCHAR, $sessions::VARCHAR) END
FROM s LEFT JOIN g USING (cs) LEFT JOIN iss USING (cs)"""

# Chunk start of a bar: floor to a multiple of the span (floor-mod, correct for any sign).
_HASH_SQL = f"""
WITH a AS ({{rows}}),
g AS (
    SELECT ms - (((ms % $span::BIGINT) + $span::BIGINT) % $span::BIGINT) AS cs,
           {_ROW_HASH} AS hb, count(*) AS n
    FROM (SELECT epoch_ms(ts) AS ms, * FROM a)
    GROUP BY cs
),
s AS (SELECT unnest($starts::BIGINT[]) AS cs),
{_ISSUES}
{_FINAL}
"""

# The same hash over a page already read (registered as `_page`), for one span.
_PAGE_HASH_SQL = f"""
WITH s AS (SELECT $start::BIGINT AS cs),
g AS (SELECT $start::BIGINT AS cs, {_ROW_HASH} AS hb, count(*) AS n FROM _page),
{_ISSUES}
{_FINAL}
"""


def _check(adjust: str, sessions: str) -> None:
    if adjust not in ("raw", "split") or sessions not in ("regular", "all"):
        raise ValueError(f"bad adjust/sessions: {adjust!r}/{sessions!r}")


def input_hashes(
    db: MarketDB,
    instrument_id: int,
    tf: str,
    source: str,
    adjust: str,
    sessions: str,
    starts: list[int],
) -> dict[int, tuple[int, int]]:
    """chunk_start -> (input_hash, n_bars) for each start, in one query.

    A span with no bars gets (EMPTY_INPUT_HASH, 0)."""
    _check(adjust, sessions)
    if not starts:
        return {}
    span = chunks.chunk_span_ms(tf)
    params: dict[str, object] = {
        "iid": instrument_id,
        "tf": tf,
        "src": source,
        "lo": min(starts),
        "hi": max(starts) + span - 1,
        "span": span,
        "starts": list(starts),
        "adjust": adjust,
        "sessions": sessions,
    }
    with db.cursor() as cur:
        rows_sql = _bars_sql(sessions)
        if adjust == "split":
            factors: pa.Table = _factor_intervals(cur, instrument_id, source)
            if factors.num_rows:
                cur.register("_split_factors", factors)
                rows_sql = _adjusted_sql(rows_sql)
        result = cur.execute(_HASH_SQL.format(rows=rows_sql), params).fetchall()
    out = {int(cs): (int(h), int(n)) for cs, n, h in result}
    return {s: out[s] for s in starts}


def page_input_hash(
    db: MarketDB,
    page: pa.Table,
    instrument_id: int,
    tf: str,
    source: str,
    adjust: str,
    sessions: str,
    start: int,
) -> tuple[int, int]:
    """(input_hash, n_bars) of the span at `start`, hashing the bars of `page` (exactly what
    `read_bars` returned for that span, with the same adjust and sessions) instead of
    reading them again. Equal to `input_hashes(...)[start]` for the same data."""
    _check(adjust, sessions)
    params: dict[str, object] = {
        "iid": instrument_id,
        "tf": tf,
        "src": source,
        "span": chunks.chunk_span_ms(tf),
        "start": start,
        "adjust": adjust,
        "sessions": sessions,
    }
    with db.cursor() as cur:
        cur.register("_page", page)
        try:
            row = cur.execute(_PAGE_HASH_SQL, params).fetchall()[0]
        finally:
            cur.unregister("_page")
    return int(row[2]), int(row[1])


def chain_key(
    prev: int, input_hash: int, spec_key: str, engine_version: str, schema_version: int
) -> int:
    """Unsigned 64-bit key of a chunk: blake2b over a canonical, length-prefixed encoding."""
    spec = spec_key.encode()
    ver = engine_version.encode()
    data = (
        struct.pack(">QQ", prev, input_hash)
        + struct.pack(">I", len(spec)) + spec
        + struct.pack(">I", len(ver)) + ver
        + struct.pack(">I", schema_version)
    )  # fmt: skip
    digest = hashlib.blake2b(data, digest_size=8, person=_CHAIN_PERSON).digest()
    return int.from_bytes(digest, "big")


def digest_from_md5(md5_hex: str) -> int:
    """The 64-bit link of a stored state, from DuckDB's `md5(state)` of its encoded text."""
    return int(md5_hex[:16], 16)


def state_digest(state: State | None) -> int:
    """The link a rolling chunk takes from the state it starts from (FIRST_LINK for none).
    Equal to `digest_from_md5(md5(encoded state))` computed in DuckDB."""
    if state is None:
        return FIRST_LINK
    return digest_from_md5(hashlib.md5(encode_state(state).encode()).hexdigest())
