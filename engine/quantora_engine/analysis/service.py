"""The analysis compute core: plan which chunks are stale, compute them incrementally.

A series is split into epoch-aligned chunks (`analysis/chunks.py`) from the chunk of the
dataset's first bar. Each chunk of each indicator has a 64-bit chain key; a stored chunk is
valid only when its key equals the key computed now.

- Recursive indicators (`ema`, `rsi`, `macd`, `atr`, `obv`) chain on the previous chunk's
  KEY: a change anywhere invalidates that chunk and every later one.
- Rolling and anchored ones (`sma`, `bbands`, `relvol`, `relvol_tod`, `vwap`) chain on a digest
  of the previous chunk's carried STATE (their whole dependency on the past). A change invalidates
  its chunk, and a later chunk only if the state it starts from changed. While the previous
  chunk is still to be recomputed that state is unknown, so the chunk counts as stale until
  `execute` gets there and can compare.

Everything here is synchronous DuckDB and numeric work: never call it on the event loop.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, cast

import numpy as np
import pyarrow as pa

from quantora_engine.analysis import chunks
from quantora_engine.analysis import fingerprint as fp
from quantora_engine.analysis.annualise import periods_per_year
from quantora_engine.analysis.cache import AnalysisCache, ChunkKey, StoredChunk
from quantora_engine.analysis.errors import WindowTooLarge
from quantora_engine.analysis.evidence import (
    PROVISIONAL_MESSAGE,
    EvidenceMeta,
    IndicatorInstance,
    Provisional,
    to_schema_metadata,
)
from quantora_engine.analysis.kernels import KernelInput, State, anchor_keys, run_kernel, slot_keys
from quantora_engine.analysis.registry import REGISTRY, ResolvedSpec, column_names, volume_window
from quantora_engine.data.bars import read_bars
from quantora_engine.data.coverage import Coverage, CoverageRepo
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT, flag_page
from quantora_engine.data.instruments import InstrumentRepo
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION, MarketDB

MAX_WINDOW_BARS = 20_000

Sessions = Literal["regular", "all"]
Adjust = Literal["raw", "split"]


class PlanOutdated(Exception):
    """The bars of a chunk changed between `plan` and its read (a sync landed). Nothing was
    stored for that chunk; plan again."""


class CacheEvicted(PlanOutdated):
    """A needed chunk's values left the cache before they were read (the bars did not change)."""


@dataclass(frozen=True)
class SeriesRequest:
    instrument_id: int
    tf: str
    source: str
    adjust: str
    sessions: str
    start: int  # epoch ms, inclusive
    end: int
    specs: tuple[ResolvedSpec, ...]


@dataclass(frozen=True)
class ChunkPlan:
    start: int
    n_bars: int
    input_hash: int


@dataclass
class SpecPlan:
    """Per-spec plan state. `keys[i]` is None only while chunk i's starting state is unknown
    (a rolling spec behind a stale chunk); it is filled in by `execute`. For rolling specs
    `stale` is an upper bound until `execute` has compared the recomputed state."""

    spec: ResolvedSpec
    recursive: bool
    keys: list[int | None]  # computed chain key per chunk; None until the starting state is known
    stale: list[bool]
    stored: dict[int, tuple[int, int]]  # chunk_start -> (stored chain key, stored state link)


@dataclass
class Plan:
    """What a request needs. `stale_chunks` is an upper bound for rolling specs. After
    `PlanOutdated` (from `execute` or `read`) discard the plan and call `plan` again. Values
    `execute` computes for chunks in the requested window are kept in `computed` so `read`
    survives a cache eviction in between; nothing else is held in memory."""

    req: SeriesRequest
    asset_class: str
    chunks: list[ChunkPlan]
    specs: list[SpecPlan]
    cursor: int = 0  # the next chunk to look at
    # spec key -> (chunk index, the state that chunk ended with), kept between execute calls
    carried: dict[str, tuple[int, State]] = field(default_factory=dict)
    # (spec key, chunk index) -> values computed by execute, for chunks overlapping the window
    computed: dict[tuple[str, int], pa.Table] = field(default_factory=dict)

    @property
    def stale_chunks(self) -> int:
        return sum(1 for i in range(len(self.chunks)) if any(s.stale[i] for s in self.specs))


def _check(req: SeriesRequest) -> tuple[Adjust, Sessions]:
    if req.adjust not in ("raw", "split"):
        raise ValueError(f"unknown adjust {req.adjust!r}")
    if req.sessions not in ("regular", "all"):
        raise ValueError(f"unknown sessions {req.sessions!r}")
    return cast(Adjust, req.adjust), cast(Sessions, req.sessions)


def _window_any(flag: np.ndarray, w: int) -> np.ndarray:
    """True where any of the last w bars (the bar itself included) is flagged."""
    c = np.concatenate([[0], np.cumsum(flag, dtype=np.int64)])
    lo = np.maximum(np.arange(len(flag)) + 1 - w, 0)
    out: np.ndarray = (c[1:] - c[lo]) > 0
    return out


class AnalysisService:
    def __init__(
        self,
        db: MarketDB,
        cache: AnalysisCache,
        instruments: InstrumentRepo,
        coverage: CoverageRepo,
    ) -> None:
        self._db = db
        self._cache = cache
        self._instruments = instruments
        self._coverage = coverage

    # --- planning ---------------------------------------------------------------------------

    def _bounds(self, req: SeriesRequest, sessions: Sessions) -> tuple[int, int] | None:
        where = "instrument_id = ? AND timeframe = ? AND source = ?"
        if sessions == "regular":
            where += " AND session IN ('regular', 'na')"
        with self._db.cursor() as cur:
            row = cur.execute(
                f"SELECT epoch_ms(min(ts)), epoch_ms(max(ts)) FROM bars WHERE {where}",
                [req.instrument_id, req.tf, req.source],
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return int(row[0]), int(row[1])

    def _base(self, req: SeriesRequest, rs: ResolvedSpec) -> ChunkKey:
        return ChunkKey(req.instrument_id, req.tf, req.source, req.adjust, req.sessions, rs.key, 0)

    def _key(self, prev: int, ch: ChunkPlan, rs: ResolvedSpec) -> int:
        # fp.ENGINE_VERSION is read at call time, so a version bump takes effect at once.
        return fp.chain_key(prev, ch.input_hash, rs.key, fp.ENGINE_VERSION, CACHE_SCHEMA_VERSION)

    def plan(self, req: SeriesRequest) -> Plan:
        """The chunks from the dataset's first bar to the chunk holding `req.end`, with every
        chunk's chain key and staleness per spec. An empty dataset gives an empty plan."""
        adjust, sessions = _check(req)
        asset_class = self._instruments.get(req.instrument_id).asset_class
        bounds = self._bounds(req, sessions)
        plan_chunks: list[ChunkPlan] = []
        if bounds is not None:
            first, last = bounds
            starts = chunks.chunk_starts(first, min(req.end, last), req.tf)
            hashes = fp.input_hashes(
                self._db, req.instrument_id, req.tf, req.source, adjust, sessions, starts
            )
            # Empty spans (sparse data) are not chunks: they hold nothing and link nothing.
            plan_chunks = [ChunkPlan(s, n, h) for s, (h, n) in hashes.items() if n > 0]
        starts = [c.start for c in plan_chunks]
        specs: list[SpecPlan] = []
        for rs in req.specs:
            links = self._cache.get_links(self._base(req, rs), starts)
            stored = {s: (k, fp.digest_from_md5(md5)) for s, (k, md5) in links.items()}
            recursive = REGISTRY[rs.id].recursive
            keys: list[int | None] = []
            stale: list[bool] = []
            for i, ch in enumerate(plan_chunks):
                key: int | None
                if i == 0:
                    key = self._key(fp.FIRST_LINK, ch, rs)
                elif recursive:
                    prev = keys[i - 1]
                    assert prev is not None
                    key = self._key(prev, ch, rs)
                elif stale[i - 1]:
                    key = None  # starts from a state not computed yet
                else:
                    key = self._key(stored[plan_chunks[i - 1].start][1], ch, rs)
                keys.append(key)
                got = stored.get(ch.start)
                stale.append(key is None or got is None or got[0] != key)
            specs.append(SpecPlan(rs, recursive, keys, stale, stored))
        plan = Plan(req, asset_class, plan_chunks, specs)
        plan.cursor = next((i for i in range(len(plan_chunks)) if self._any_stale(plan, i)),
                           len(plan_chunks))  # fmt: skip
        return plan

    @staticmethod
    def _any_stale(plan: Plan, i: int) -> bool:
        return any(s.stale[i] for s in plan.specs)

    # --- execution --------------------------------------------------------------------------

    def _chunk_key(self, plan: Plan, sp: SpecPlan, i: int) -> ChunkKey:
        r = plan.req
        return ChunkKey(
            r.instrument_id, r.tf, r.source, r.adjust, r.sessions, sp.spec.key, plan.chunks[i].start
        )

    def _link(self, plan: Plan, sp: SpecPlan, i: int) -> int:
        """The state link a rolling chunk starts from: the carried state, else the stored
        state of the (valid) previous chunk."""
        if i == 0:
            return fp.FIRST_LINK
        carried = plan.carried.get(sp.spec.key)
        if carried is not None and carried[0] == i - 1:
            return fp.state_digest(carried[1])
        assert not sp.stale[i - 1]
        return sp.stored[plan.chunks[i - 1].start][1]

    def _prev_state(self, plan: Plan, sp: SpecPlan, i: int) -> tuple[bool, State | None]:
        """The state chunk i starts from; (False, None) when the stored previous chunk is
        gone or no longer the one planned (evicted or replaced since)."""
        if i == 0:
            return True, None
        carried = plan.carried.get(sp.spec.key)
        if carried is not None and carried[0] == i - 1:
            return True, carried[1]
        prev = None if sp.stale[i - 1] else self._cache.get(self._chunk_key(plan, sp, i - 1))
        if prev is not None and prev.chain_key == sp.keys[i - 1]:
            return True, prev.state
        return False, None

    def execute(
        self,
        plan: Plan,
        *,
        max_chunks: int,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> int:
        """Compute stale chunks in chain order, at most `max_chunks`, stopping early when
        `should_stop()` (polled before each chunk) says so. Each computed chunk is one cache
        write per stale spec. Returns the chunks computed by this call; resumable.

        Raises `PlanOutdated` when a chunk's bars changed since `plan`: discard the plan and
        plan again."""
        done = 0
        i = plan.cursor
        n = len(plan.chunks)
        while i < n:
            # Refine first: a rolling chunk planned stale may still hold the right values
            # (its link is unchanged); finding that out is free, so it never waits on the budget.
            for sp in plan.specs:
                if sp.stale[i] and not sp.recursive:
                    key = self._key(self._link(plan, sp, i), plan.chunks[i], sp.spec)
                    sp.keys[i] = key
                    got = sp.stored.get(plan.chunks[i].start)
                    if got is not None and got[0] == key:
                        sp.stale[i] = False
            if not self._any_stale(plan, i):
                i += 1
                continue
            if done >= max_chunks or should_stop():
                break
            todo: list[tuple[SpecPlan, State | None]] = []
            back: int | None = None
            for sp in plan.specs:
                if not sp.stale[i]:
                    continue
                ok, state = self._prev_state(plan, sp, i)
                if not ok:
                    # Recompute the previous chunk first (it can no longer give its state).
                    sp.stale[i - 1] = True
                    sp.stored.pop(plan.chunks[i - 1].start, None)
                    back = i - 1 if back is None else min(back, i - 1)
                    continue
                todo.append((sp, state))
            if back is not None:
                i = back
                continue
            if todo:
                self._compute(plan, i, todo)
                done += 1
            i += 1
        plan.cursor = i
        return done

    def _read(self, plan: Plan, i: int, need_anchor: bool, need_slot: bool) -> KernelInput:
        r = plan.req
        adjust, sessions = _check(r)
        ch = plan.chunks[i]
        span = chunks.chunk_span_ms(r.tf)
        page = read_bars(
            self._db, r.instrument_id, r.tf, r.source,
            start=ch.start, end=ch.start + span - 1, sessions=sessions, adjust=adjust,
        )  # fmt: skip
        page = flag_page(self._db, page, r.instrument_id, r.tf, r.source, sessions=sessions)
        # Fingerprint the bars actually read (and the issues, after flag_page read them):
        # equal to the plan means the key stored with these values is the key of what was
        # computed. A sync landing in between makes the plan outdated, never the cache wrong.
        now = fp.page_input_hash(
            self._db, page, r.instrument_id, r.tf, r.source, adjust, sessions, ch.start
        )
        if now != (ch.input_hash, ch.n_bars):
            raise PlanOutdated(f"chunk {ch.start} changed after planning")
        ts = page.column("ts").cast(pa.int64()).to_numpy()
        flags = page.column("flags").to_numpy()
        return KernelInput(
            ts=ts,
            high=page.column("high").to_numpy(),
            low=page.column("low").to_numpy(),
            close=page.column("close").to_numpy(),
            volume=page.column("volume").to_numpy(),
            volume_missing=(flags & MISSING_VOLUME_BIT) != 0,
            anchor=anchor_keys(ts, plan.asset_class)
            if need_anchor
            else np.zeros(len(ts), dtype=np.int64),
            slot=slot_keys(ts, plan.asset_class)
            if need_slot
            else np.zeros(len(ts), dtype=np.int64),
            periods_per_year=periods_per_year(r.tf, plan.asset_class),
        )

    def _compute(self, plan: Plan, i: int, todo: list[tuple[SpecPlan, State | None]]) -> None:
        x = self._read(
            plan,
            i,
            any(sp.spec.id == "vwap" for sp, _ in todo),
            any(sp.spec.id == "relvol_tod" for sp, _ in todo),
        )
        for sp, state in todo:
            key = sp.keys[i]
            assert key is not None
            outputs, new_state = run_kernel(sp.spec, x, state)
            names = [o.name for o in REGISTRY[sp.spec.id].outputs]
            values = pa.table({name: pa.array(outputs[name], pa.float64()) for name in names})
            self._cache.put(
                self._chunk_key(plan, sp, i),
                StoredChunk(key, plan.chunks[i].n_bars, values, new_state),
            )
            plan.carried[sp.spec.key] = (i, new_state)
            sp.stored[plan.chunks[i].start] = (key, fp.state_digest(new_state))
            sp.stale[i] = False
            if self._in_window(plan, i):
                plan.computed[(sp.spec.key, i)] = values

    # --- reading ----------------------------------------------------------------------------

    @staticmethod
    def _in_window(plan: Plan, i: int) -> bool:
        ch = plan.chunks[i]
        span = chunks.chunk_span_ms(plan.req.tf)
        return ch.start + span - 1 >= plan.req.start and ch.start <= plan.req.end

    def _window_bars(self, req: SeriesRequest, sessions: Sessions) -> int:
        where = (
            "instrument_id = ? AND timeframe = ? AND source = ? "
            "AND ts >= make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ "
            "AND ts <= make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ"
        )
        if sessions == "regular":
            where += " AND session IN ('regular', 'na')"
        with self._db.cursor() as cur:
            row = cur.execute(
                f"SELECT count(*) FROM bars WHERE {where}",
                [req.instrument_id, req.tf, req.source, req.start, req.end],
            ).fetchone()
        return int(row[0]) if row else 0

    def _chunk_values(self, plan: Plan, sp: SpecPlan, i: int) -> pa.Table:
        """The values of chunk i as planned: the cached chunk when it still has the planned
        key, else what this plan's `execute` computed."""
        got = self._cache.get(self._chunk_key(plan, sp, i))
        if got is not None and got.chain_key == sp.keys[i] and got.n_rows == plan.chunks[i].n_bars:
            return got.values
        kept = plan.computed.get((sp.spec.key, i))
        if kept is None:
            raise CacheEvicted(
                f"chunk {plan.chunks[i].start} of {sp.spec.key} is gone from the cache"
            )
        return kept

    def check_window(self, req: SeriesRequest) -> None:
        """Raise `WindowTooLarge` when `req.start..req.end` holds more than 20,000 bars.
        Callers should call this before `plan` so no compute is spent on a refused request;
        `read` calls it too."""
        _, sessions = _check(req)
        if self._window_bars(req, sessions) > MAX_WINDOW_BARS:
            raise WindowTooLarge(
                f"That range holds more than {MAX_WINDOW_BARS:,} bars.",
                "Ask for a shorter range.",
            )

    def read_window(self, req: SeriesRequest) -> tuple[pa.Table, np.ndarray]:
        """The bars of `req.start..req.end` as stored (no indicators) and their quality flags,
        for the statistics endpoint. Refuses a window over the 20,000-bar cap. Blocking."""
        adjust, sessions = _check(req)
        self.check_window(req)
        page = read_bars(
            self._db, req.instrument_id, req.tf, req.source,
            start=req.start, end=req.end, sessions=sessions, adjust=adjust,
        )  # fmt: skip
        page = flag_page(self._db, page, req.instrument_id, req.tf, req.source, sessions=sessions)
        flags: np.ndarray = page.column("flags").to_numpy()
        return page, flags

    def datasets(self, instrument_id: int, source: str | None) -> dict[str, Coverage]:
        """The timeframes an instrument has bars for, longest first, each with the dataset the
        analysis reads: the primary one when `source` is None, else the named source's. A
        dataset without bars is left out. Blocking."""
        rows = [
            c
            for c in self._coverage.get(instrument_id)
            if c.bar_count > 0 and (c.is_primary if source is None else c.source == source)
        ]
        rows.sort(key=lambda c: TF_MS[c.timeframe], reverse=True)
        return {c.timeframe: c for c in rows}

    def read_latest(
        self,
        instrument_id: int,
        tf: str,
        source: str,
        *,
        adjust: str,
        sessions: str,
        n: int,
        before: int | None = None,
    ) -> tuple[pa.Table, np.ndarray]:
        """The latest `n` bars of a dataset as stored (adjusted as asked) and their quality
        flags, for the multi-timeframe summary. Blocking."""
        req = SeriesRequest(instrument_id, tf, source, adjust, sessions, 0, 0, ())
        adj, ses = _check(req)
        page = read_bars(
            self._db, instrument_id, tf, source, limit=n, sessions=ses, adjust=adj, before=before
        )
        page = flag_page(self._db, page, instrument_id, tf, source, sessions=ses)
        flags: np.ndarray = page.column("flags").to_numpy()
        return page, flags

    def read(
        self, plan: Plan, *, provisional: bool, notes: list[str]
    ) -> tuple[pa.Table, EvidenceMeta]:
        """The request window as a table (`ts`, every spec's output columns, `flags`) and its
        evidence, assembled from the cached chunks the plan names. Each chunk overlapping the
        window is re-checked against the plan: its bars (adjusted values, volume, session) and
        data_issues rows must hash to the planned input hash and the row count must match, else
        `PlanOutdated` (discard the plan and plan again). So the result is exactly the data the
        plan was made from. The plan must be fully executed. Raises `WindowTooLarge` for more
        than 20,000 bars, and `PlanOutdated` also when a needed chunk's values are gone.

        `input_fingerprint` is the chain key of the first spec's last planned chunk: a chain
        over all bars from the series start to the end of the planned series (the chunk holding
        `req.end`), including the spec id, its params and the engine version. It depends on
        which spec comes first. `first_valid` and the warm-up null count are series-wide."""
        r = plan.req
        _, sessions = _check(r)
        if plan.stale_chunks:
            raise ValueError("The plan still has stale chunks; execute it first.")
        self.check_window(r)
        ts_parts: list[np.ndarray] = []
        flag_parts: list[np.ndarray] = []
        col_parts: dict[str, list[np.ndarray]] = {c: [] for rs in r.specs for c in column_names(rs)}
        span = chunks.chunk_span_ms(r.tf)
        for i, ch in enumerate(plan.chunks):
            if not self._in_window(plan, i):
                continue
            page = read_bars(
                self._db, r.instrument_id, r.tf, r.source,
                start=ch.start, end=ch.start + span - 1, sessions=sessions,
                adjust=cast(Adjust, r.adjust),
            )  # fmt: skip
            if page.num_rows != ch.n_bars:
                raise PlanOutdated(f"chunk {ch.start} changed after planning")
            page = flag_page(self._db, page, r.instrument_id, r.tf, r.source, sessions=sessions)
            now = fp.page_input_hash(
                self._db, page, r.instrument_id, r.tf, r.source, r.adjust, sessions, ch.start
            )
            if now != (ch.input_hash, ch.n_bars):
                raise PlanOutdated(f"chunk {ch.start} changed after planning")
            ts_parts.append(page.column("ts").cast(pa.int64()).to_numpy())
            flag_parts.append(page.column("flags").to_numpy())
            for sp in plan.specs:
                values = self._chunk_values(plan, sp, i)
                for o in REGISTRY[sp.spec.id].outputs:
                    name = f"{sp.spec.prefix}.{o.name}"
                    col_parts[name].append(values.column(o.name).to_numpy())
        ts = np.concatenate(ts_parts) if ts_parts else np.zeros(0, dtype=np.int64)
        flags = np.concatenate(flag_parts) if flag_parts else np.zeros(0, dtype=np.uint8)
        keep = (ts >= r.start) & (ts <= r.end)
        head = self._head_missing(plan, flags[ts < r.start], sessions)
        ts, flags = ts[keep], flags[keep]
        arrays: dict[str, np.ndarray] = {
            c: (np.concatenate(p)[keep] if p else np.zeros(0, dtype=np.float64))
            for c, p in col_parts.items()
        }
        evidence = self._evidence(plan, ts, flags, arrays, provisional, notes, head)
        fields = [pa.field("ts", pa.int64())]
        columns: list[pa.Array] = [pa.array(ts, pa.int64())]
        for sp in plan.specs:
            for o in REGISTRY[sp.spec.id].outputs:
                name = f"{sp.spec.prefix}.{o.name}"
                arr = arrays[name]
                if o.kind == "flag":
                    fields.append(pa.field(name, pa.uint8()))
                    columns.append(pa.array(np.nan_to_num(arr).astype(np.uint8), pa.uint8()))
                else:
                    fields.append(pa.field(name, pa.float64()))
                    columns.append(pa.array(arr, pa.float64(), mask=np.isnan(arr)))
        fields.append(pa.field("flags", pa.uint8()))
        columns.append(pa.array(flags, pa.uint8()))
        schema = pa.schema(fields).with_metadata(to_schema_metadata(evidence))
        return pa.Table.from_arrays(columns, schema=schema), evidence

    def _head_missing(self, plan: Plan, pre_start: np.ndarray, sessions: Sessions) -> np.ndarray:
        """Missing-volume flags of the bars just before the request start (oldest first), as many
        as the widest volume window needs (w - 1). Null reasons are then series-wide: they do not
        change when the user pans the range start."""
        r = plan.req
        need = max(
            (volume_window(sp.spec) - 1 for sp in plan.specs if REGISTRY[sp.spec.id].needs_volume),
            default=0,
        )
        if need <= 0:
            return np.zeros(0, dtype=np.bool_)
        head = (pre_start & MISSING_VOLUME_BIT) != 0
        span = chunks.chunk_span_ms(r.tf)
        first = next((i for i in range(len(plan.chunks)) if self._in_window(plan, i)), None)
        i = (first if first is not None else len(plan.chunks)) - 1
        while len(head) < need and i >= 0:
            ch = plan.chunks[i]
            page = read_bars(
                self._db, r.instrument_id, r.tf, r.source,
                start=ch.start, end=ch.start + span - 1, sessions=sessions,
                adjust=cast(Adjust, r.adjust),
            )  # fmt: skip
            page = flag_page(self._db, page, r.instrument_id, r.tf, r.source, sessions=sessions)
            earlier = (page.column("flags").to_numpy() & MISSING_VOLUME_BIT) != 0
            head = np.concatenate([earlier, head])
            i -= 1
        out: np.ndarray = head[max(0, len(head) - need) :]
        return out

    def _first_valid_ts(
        self,
        plan: Plan,
        sp: SpecPlan,
        outputs: list[str],
        ts: np.ndarray,
        null: dict[str, np.ndarray],
    ) -> dict[str, int | None]:
        """Series-wide ts of each output's first non-null value, in one pass over the spec's
        chunks (each is fetched once, however many outputs). Looks through the chunks from the
        series start up to the window's first chunk, stopping once every output has a value;
        from there the window holds it."""
        r = plan.req
        span = chunks.chunk_span_ms(r.tf)
        found: dict[str, int | None] = {}
        for i, ch in enumerate(plan.chunks):
            if self._in_window(plan, i) or len(found) == len(outputs):
                break
            table = self._chunk_values(plan, sp, i)
            ts_chunk: np.ndarray | None = None
            for out in outputs:
                if out in found:
                    continue
                valid = np.flatnonzero(~np.isnan(table.column(out).to_numpy()))
                if not len(valid):
                    continue
                if ts_chunk is None:
                    page = read_bars(
                        self._db, r.instrument_id, r.tf, r.source,
                        start=ch.start, end=ch.start + span - 1,
                        sessions=cast(Sessions, r.sessions), adjust=cast(Adjust, r.adjust),
                    )  # fmt: skip
                    ts_chunk = page.column("ts").cast(pa.int64()).to_numpy()
                found[out] = int(ts_chunk[int(valid[0])])
        for out in outputs:
            if out not in found:
                valid = np.flatnonzero(~null[out])
                found[out] = int(ts[valid[0]]) if len(valid) else None
        return found

    def _evidence(
        self,
        plan: Plan,
        ts: np.ndarray,
        flags: np.ndarray,
        arrays: dict[str, np.ndarray],
        provisional: bool,
        notes: list[str],
        head_missing: np.ndarray | None = None,
    ) -> EvidenceMeta:
        r = plan.req
        cov = next(
            (
                c
                for c in self._coverage.get(r.instrument_id)
                if c.timeframe == r.tf and c.source == r.source
            ),
            None,
        )
        volume_scope: Literal["single_venue", "consolidated", "unknown"] = "unknown"
        if cov is not None and cov.volume_scope in ("single_venue", "consolidated"):
            volume_scope = cast(Literal["single_venue", "consolidated"], cov.volume_scope)
        derived_from = cov.derived_from if cov is not None else None
        missing = (flags & MISSING_VOLUME_BIT) != 0
        head = head_missing if head_missing is not None else np.zeros(0, dtype=np.bool_)
        wide_missing = np.concatenate([head, missing])  # the bars before the range, then the range
        first_valid: dict[str, int | None] = {}
        null_counts: dict[str, dict[str, int]] = {}
        needs_volume = False
        for sp in plan.specs:
            ind = REGISTRY[sp.spec.id]
            needs_volume = needs_volume or ind.needs_volume
            value_outs = [o for o in ind.outputs if o.kind != "flag"]
            nulls = {o.name: np.isnan(arrays[f"{sp.spec.prefix}.{o.name}"]) for o in value_outs}
            firsts = self._first_valid_ts(plan, sp, [o.name for o in value_outs], ts, nulls)
            for o in value_outs:
                name = f"{sp.spec.prefix}.{o.name}"
                null = nulls[o.name]
                fv = firsts[o.name]
                first_valid[name] = fv
                early = ts < fv if fv is not None else np.ones(len(ts), dtype=bool)
                # Precedence: a null whose window holds a missing-volume bar is `missing_volume`,
                # warm-up nulls with a partial window included (deliberate), else warmup or
                # undefined. The window reaches back before the range start via `head`.
                by_volume = (
                    null & _window_any(wide_missing, volume_window(sp.spec))[len(head) :]
                    if ind.needs_volume
                    else np.zeros_like(null)
                )
                rest = null & ~by_volume
                reasons = {
                    "missing_volume": int(by_volume.sum()),
                    "warmup": int((rest & early).sum()),
                    "undefined": int((rest & ~early).sum()),
                }
                reasons = {k: v for k, v in reasons.items() if v}
                if reasons:
                    null_counts[name] = reasons
        flagged = {"gap": int(((flags & GAP_BIT) != 0).sum())}
        flagged.update({k: int(((flags & b) != 0).sum()) for k, b in KIND_BITS.items()})
        out_notes: list[str] = []
        if needs_volume:
            if volume_scope == "single_venue":
                out_notes.append("volume is from a single venue")
            if r.source.startswith("derived:") or derived_from:
                out_notes.append("regular-session volume only")
            n_missing = int(missing.sum())
            if len(ts) and n_missing == len(ts):
                out_notes.append("no volume for this range")
            elif n_missing:
                out_notes.append(f"volume missing for {n_missing} bars in this range")
        if any(sp.spec.id == "hv" for sp in plan.specs):
            ppy = periods_per_year(r.tf, plan.asset_class)
            out_notes.append(
                f"Historical volatility is annualised with {ppy:g} bars per year "
                f"({plan.asset_class}, {r.tf}); overnight gaps are included in intraday returns"
                + (
                    "; the same constants are used for all sessions"
                    if plan.asset_class in ("equity", "etf") and r.sessions == "all"
                    else ""
                )
            )
        if provisional:
            out_notes.append(PROVISIONAL_MESSAGE)
        fingerprint = ""
        if plan.chunks and plan.specs and plan.specs[0].keys[-1] is not None:
            fingerprint = f"{plan.specs[0].keys[-1]:016x}"
        bounds = self._bounds(r, cast(Sessions, r.sessions))
        return EvidenceMeta(
            engine_version=fp.ENGINE_VERSION,
            schema_version=CACHE_SCHEMA_VERSION,
            instrument_id=r.instrument_id,
            timeframe=r.tf,
            source=r.source,
            adjust=r.adjust,
            sessions=r.sessions,
            volume_scope=volume_scope,
            derived_from=derived_from,
            range_start=r.start,
            range_end=r.end,
            series_start=bounds[0] if bounds and plan.chunks else None,
            first_valid=first_valid,
            indicators=[
                IndicatorInstance(
                    id=sp.spec.id,
                    key=sp.spec.key,
                    params=dict(sp.spec.params),
                    family=REGISTRY[sp.spec.id].family,
                    inputs=list(REGISTRY[sp.spec.id].inputs),
                )
                for sp in plan.specs
            ],
            input_fingerprint=fingerprint,
            flagged_counts={k: v for k, v in flagged.items() if v},
            null_counts=null_counts,
            notes=[*out_notes, *notes],
            provisional=Provisional(active=provisional, message=PROVISIONAL_MESSAGE)
            if provisional
            else Provisional(),
        )
