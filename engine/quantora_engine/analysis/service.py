"""The analysis compute core: plan which chunks are stale, compute them incrementally.

A series is split into epoch-aligned chunks (`analysis/chunks.py`) from the chunk of the
dataset's first bar. Each chunk of each indicator has a 64-bit chain key; a stored chunk is
valid only when its key equals the key computed now.

- Recursive indicators (`ema`, `rsi`, `macd`, `atr`, `obv`) chain on the previous chunk's
  KEY: a change anywhere invalidates that chunk and every later one.
- Rolling and anchored ones (`sma`, `bbands`, `relvol`, `vwap`) chain on a digest of the
  previous chunk's carried STATE (their whole dependency on the past). A change invalidates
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
from quantora_engine.analysis.cache import AnalysisCache, ChunkKey, StoredChunk
from quantora_engine.analysis.kernels import KernelInput, State, anchor_keys, run_kernel
from quantora_engine.analysis.registry import REGISTRY, ResolvedSpec
from quantora_engine.data.bars import read_bars
from quantora_engine.data.coverage import CoverageRepo
from quantora_engine.data.flags import MISSING_VOLUME_BIT, flag_page
from quantora_engine.data.instruments import InstrumentRepo
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION, MarketDB

Sessions = Literal["regular", "all"]
Adjust = Literal["raw", "split"]


class PlanOutdated(Exception):
    """The bars of a chunk changed between `plan` and its read (a sync landed). Nothing was
    stored for that chunk; plan again."""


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
    spec: ResolvedSpec
    recursive: bool
    keys: list[int | None]  # computed chain key per chunk; None until the starting state is known
    stale: list[bool]
    stored: dict[int, tuple[int, int]]  # chunk_start -> (stored chain key, stored state link)


@dataclass
class Plan:
    req: SeriesRequest
    asset_class: str
    chunks: list[ChunkPlan]
    specs: list[SpecPlan]
    cursor: int = 0  # the next chunk to look at
    # spec key -> (chunk index, the state that chunk ended with), kept between execute calls
    carried: dict[str, tuple[int, State]] = field(default_factory=dict)

    @property
    def stale_chunks(self) -> int:
        return sum(1 for i in range(len(self.chunks)) if any(s.stale[i] for s in self.specs))


def _check(req: SeriesRequest) -> tuple[Adjust, Sessions]:
    if req.adjust not in ("raw", "split"):
        raise ValueError(f"unknown adjust {req.adjust!r}")
    if req.sessions not in ("regular", "all"):
        raise ValueError(f"unknown sessions {req.sessions!r}")
    return cast(Adjust, req.adjust), cast(Sessions, req.sessions)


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
        write per stale spec. Returns the chunks computed by this call; resumable."""
        done = 0
        i = plan.cursor
        n = len(plan.chunks)
        while i < n:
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
                if not sp.recursive:
                    key = self._key(self._link(plan, sp, i), plan.chunks[i], sp.spec)
                    sp.keys[i] = key
                    got = sp.stored.get(plan.chunks[i].start)
                    if got is not None and got[0] == key:
                        sp.stale[i] = False  # the state it starts from did not change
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

    def _read(self, plan: Plan, i: int, need_anchor: bool) -> KernelInput:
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
        )

    def _compute(self, plan: Plan, i: int, todo: list[tuple[SpecPlan, State | None]]) -> None:
        x = self._read(plan, i, any(sp.spec.id == "vwap" for sp, _ in todo))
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
