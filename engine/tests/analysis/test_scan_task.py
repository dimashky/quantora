"""The `scan_run` task: universe, batches, resume, pause, cancel, pressure, persistence."""

import asyncio
import dataclasses
import json
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from quantora_engine.analysis import scan, scan_task
from quantora_engine.analysis.errors import BadParams
from quantora_engine.analysis.scan import ScanBody
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import NotFound
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES
from quantora_engine.tasks.model import TaskRecord, TaskState
from quantora_engine.tasks.queue import TaskContext
from tests.api.seed import DAY, HOUR, T0, add_instrument, seed_bars

_DONE = ("completed", "failed", "cancelled", "interrupted")


@pytest.fixture
async def eng(ctx: EngineContext) -> AsyncIterator[EngineContext]:
    yield ctx
    ctx.rm.on_pressure(PressureState.NORMAL)
    await ctx.queue.shutdown(timeout_s=2)
    await ctx.gateway.aclose()
    ctx.bus.close()


def seed_universe(
    ctx: EngineContext, n: int, bars: int = 100, *, t0: int = T0, prefix: str = "S"
) -> list[int]:
    """n instruments with `bars` daily bars each; the close rises one point a bar from a base
    that grows with the index, so the 5-bar return falls from the first to the last."""
    ids = []
    for i in range(n):
        iid = add_instrument(ctx, f"{prefix}{i:03d}")
        seed_bars(ctx, iid, "1D", "alpaca", bars, step=DAY, t0=t0, base=50.0 + 5.0 * i)
        ids.append(iid)
    return ids


def watchlist(ctx: EngineContext, ids: list[int], name: str = "Mine") -> int:
    with ctx.app_db.tx() as conn:
        wid = int(
            conn.execute("INSERT INTO watchlists (name, sort) VALUES (?, 0)", (name,)).lastrowid
            or 0
        )
        conn.executemany(
            "INSERT INTO watchlist_items (watchlist_id, instrument_id, sort) VALUES (?, ?, ?)",
            [(wid, iid, k) for k, iid in enumerate(ids)],
        )
    return wid


def body(
    conditions: list[dict[str, Any]] | None = None, *, universe: dict[str, Any] | None = None,
    **kw: Any,
) -> ScanBody:  # fmt: skip
    return ScanBody.model_validate(
        {
            "universe": universe or {"kind": "all"},
            "tf": "1D",
            "conditions": conditions or [{"feature": "ret_5", "op": ">", "value": 0}],
            **kw,
        }
    )


async def start(ctx: EngineContext, b: ScanBody) -> str:
    params = await asyncio.to_thread(scan_task.prepare, ctx, b)
    return scan_task.submit_scan(ctx, params).task_id


async def finished(ctx: EngineContext, task_id: str) -> TaskRecord:
    async with asyncio.timeout(30):
        while (rec := ctx.queue.get(task_id)).state not in _DONE:
            await asyncio.sleep(0.01)
    return rec


async def wait_state(ctx: EngineContext, task_id: str, state: TaskState) -> TaskRecord:
    async with asyncio.timeout(15):
        while (rec := ctx.queue.get(task_id)).state is not state:
            await asyncio.sleep(0.005)
    return rec


class Reader:
    """Wraps the bar reader: records reads and the order of events, and can stop in the worker
    thread at the `block_at`-th read until `go` is set, or sleep on every read."""

    def __init__(self, ctx: EngineContext, monkeypatch: pytest.MonkeyPatch) -> None:
        self.events: list[tuple[str, int]] = []
        self.reads = 0
        self.block_at: int | None = None
        self.sleep_s = 0.0
        self.reached = threading.Event()
        self.go = threading.Event()
        real = ctx.analysis.read_latest

        def read(iid: int, *a: Any, **kw: Any) -> Any:
            self.reads += 1
            self.events.append(("read", iid))
            if self.reads == self.block_at:
                self.reached.set()
                self.go.wait(15)
            if self.sleep_s:
                time.sleep(self.sleep_s)
            return real(iid, *a, **kw)

        monkeypatch.setattr(ctx.analysis, "read_latest", read)
        compute = scan_task.compute_features

        def counted(*a: Any, **kw: Any) -> Any:
            self.events.append(("compute", self.reads))
            return compute(*a, **kw)

        monkeypatch.setattr(scan_task, "compute_features", counted)

    async def reached_block(self) -> None:
        async with asyncio.timeout(15):
            while not self.reached.is_set():
                await asyncio.sleep(0.005)


@pytest.fixture
def reader(eng: EngineContext, monkeypatch: pytest.MonkeyPatch) -> Reader:
    return Reader(eng, monkeypatch)


@pytest.fixture
def states(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every checkpoint state a scan saves, in order."""
    saved: list[dict[str, Any]] = []
    real = TaskContext.checkpoint

    async def checkpoint(self: TaskContext, state: dict[str, Any], **kw: Any) -> None:
        saved.append(json.loads(json.dumps(state)))
        await real(self, state, **kw)

    monkeypatch.setattr(TaskContext, "checkpoint", checkpoint)
    return saved


def run_ids(ctx: EngineContext) -> list[int]:
    return [r.id for r in ctx.scans.list_runs()]


# -- universe and skipping ------------------------------------------------------------------


async def test_instrument_under_60_bars_is_skipped_with_reason(eng: EngineContext) -> None:
    ok = seed_universe(eng, 2)
    short = add_instrument(eng, "SHORT")
    seed_bars(eng, short, "1D", "alpaca", 40, step=DAY)
    empty = add_instrument(eng, "EMPTY")  # in the watchlist, but no daily bars at all
    wid = watchlist(eng, [*ok, short, empty])
    rec = await finished(eng, await start(eng, body(universe={"kind": "watchlist", "id": wid})))
    assert rec.state is TaskState.COMPLETED
    assert rec.result is not None
    run_id = rec.result["run_id"]
    assert rec.result["scanned"] == 2 and rec.result["skipped"] == 2 and rec.result["matched"] == 2
    skipped = {s["symbol"]: s["reason"] for s in eng.scans.skipped(run_id)}
    assert set(skipped) == {"SHORT", "EMPTY"}
    assert skipped["SHORT"] == "Only 40 1D bars; at least 60 are needed."  # the app shows it
    assert "no 1D bars" in skipped["EMPTY"]
    assert {h["symbol"] for h in eng.scans.hits(run_id)} == {"S000", "S001"}
    run = eng.scans.get_run(run_id)
    assert run is not None and run.skipped_count == 2 and run.scanned == 2


async def test_instruments_without_volume_are_scanned_not_skipped(eng: EngineContext) -> None:
    ids = seed_universe(eng, 2)
    # the first one has no volume at all: flag every bar as missing volume
    with eng.market_db.cursor() as cur:
        first, last = cur.execute(
            "SELECT min(ts), max(ts) FROM bars WHERE instrument_id = ?", [ids[0]]
        ).fetchone()
    eng.market_db.write(
        lambda conn: conn.execute(
            "INSERT INTO data_issues (instrument_id, timeframe, source, kind, ts_start, ts_end, "
            "detail) VALUES (?, '1D', 'alpaca', 'missing_volume', ?, ?, '')",
            [ids[0], first, last],
        )
    )
    b = body([{"feature": "ret_5", "op": ">", "value": 0}])
    rec = await finished(eng, await start(eng, b))
    assert rec.result is not None and rec.result["scanned"] == 2
    hits = {h["symbol"]: h for h in eng.scans.hits(rec.result["run_id"])}
    assert hits["S000"]["features"]["rel_volume"] is None
    assert hits["S000"]["features"]["ret_5"] is not None
    assert hits["S001"]["features"]["rel_volume"] == pytest.approx(1.0)
    assert hits["S000"]["caveats"]["flagged_bars"] == 100  # every bar carries the flag


async def test_corr_change_condition_requires_benchmark_in_universe(eng: EngineContext) -> None:
    ids = seed_universe(eng, 2, 150)
    nodata = add_instrument(eng, "NODATA")
    corr = [{"feature": "abs_corr_change", "op": ">=", "value": 0.0}]
    with pytest.raises(BadParams, match="benchmark"):
        scan_task.prepare(eng, body(corr))
    with pytest.raises(BadParams, match="1D"):  # a benchmark with no bars at this timeframe
        scan_task.prepare(eng, body(corr, benchmark_id=nodata))
    with pytest.raises(NotFound):
        scan_task.prepare(eng, body(corr, benchmark_id=99_999))
    params = scan_task.prepare(eng, body(corr, benchmark_id=ids[0]))
    assert params["instrument_ids"] == ids and params["config"]["benchmark_id"] == ids[0]
    # a benchmark outside the watchlist is fine: it is a reference, not a member
    wid = watchlist(eng, [ids[1]])
    only = scan_task.prepare(
        eng, body(corr, benchmark_id=ids[0], universe={"kind": "watchlist", "id": wid})
    )
    assert only["instrument_ids"] == [ids[1]]


async def test_prepare_rejects_empty_unknown_and_oversized_universes(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(BadParams, match="1D"):  # nothing in the library has daily bars
        scan_task.prepare(eng, body())
    seed_universe(eng, 3)
    with pytest.raises(NotFound):
        scan_task.prepare(eng, body(universe={"kind": "watchlist", "id": 404}))
    with pytest.raises(BadParams, match="watchlist"):
        scan_task.prepare(eng, body(universe={"kind": "watchlist"}))
    monkeypatch.setattr(scan, "MAX_UNIVERSE", 2)
    with pytest.raises(BadParams, match="most one scan takes"):
        scan_task.prepare(eng, body())


# -- the walk ----------------------------------------------------------------------------------


async def test_scan_walks_batches_with_one_batch_resident(
    eng: EngineContext, reader: Reader, states: list[dict[str, Any]]
) -> None:
    seed_universe(eng, 30)
    rec = await finished(eng, await start(eng, body()))
    assert rec.state is TaskState.COMPLETED and rec.result is not None
    assert rec.result["scanned"] == 30
    assert [s["next_index"] for s in states] == [8, 16, 24, 30]
    assert reader.reads == 30
    # bars read but not yet turned into numbers: never more than one instrument, so never
    # more than one batch (8), however many instruments there are
    resident = peak = 0
    for kind, _ in reader.events:
        resident += 1 if kind == "read" else -1
        peak = max(peak, resident)
    assert peak == 1 and resident == 0
    # the checkpoint state stays small: ids and numbers of hits only, bounded by the cap
    assert all(len(s["hits"]) <= scan.MAX_HITS for s in states)
    assert rec.progress == 1.0


async def test_scan_checkpoint_resume_gives_identical_hits(
    eng: EngineContext, reader: Reader, states: list[dict[str, Any]]
) -> None:
    seed_universe(eng, 30)
    b = body([{"feature": "ret_5", "op": "between", "value": 0.2, "value2": 3.0}])
    first = await finished(eng, await start(eng, b))
    assert first.result is not None
    full = eng.scans.hits(first.result["run_id"])
    assert 0 < len(full) < 30
    mid = next(s for s in states if s["next_index"] == 16)
    reader.reads = 0
    params = await asyncio.to_thread(scan_task.prepare, eng, b)
    tid = eng.queue.submit(
        scan_task.SCAN_TASK, {**params, "_checkpoint": mid}, "background", scan_task.ESTIMATE
    )
    second = await finished(eng, tid)
    assert second.result is not None
    assert reader.reads == 14  # only the instruments after the checkpoint were read again
    assert eng.scans.hits(second.result["run_id"]) == full
    assert {k: v for k, v in second.result.items() if k != "run_id"} == {
        k: v for k, v in first.result.items() if k != "run_id"
    }


async def test_scan_resumes_after_a_real_restart(
    paths: DataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new context over the same data dir: the stopped scan is `interrupted`, `recover()`
    marks it so, and resuming it walks only the rest and gives the uninterrupted hits."""
    b = body([{"feature": "ret_5", "op": "between", "value": 0.2, "value2": 3.0}])
    first = EngineContext.create(paths, SecretStore())
    try:
        await first.start()
        reader = Reader(first, monkeypatch)
        seed_universe(first, 30)
        done = await finished(first, await start(first, b))
        assert done.result is not None
        full = first.scans.hits(done.result["run_id"])
        assert 0 < len(full) < 30
        reader.reads = 0
        reader.sleep_s = 0.05
        tid = await start(first, b)
        async with asyncio.timeout(10):
            while reader.reads < 10:  # past the first batch's checkpoint
                await asyncio.sleep(0.01)
        await first.stop()
        assert first.queue.get(tid).state is TaskState.INTERRUPTED
    finally:
        first.close()
    second = EngineContext.create(paths, SecretStore())
    try:
        await second.start()  # runs recover()
        assert second.queue.get(tid).state is TaskState.INTERRUPTED
        reader2 = Reader(second, monkeypatch)
        second.queue.resume(tid)
        rec = await finished(second, tid)
        assert rec.state is TaskState.COMPLETED and rec.result is not None
        assert 0 < reader2.reads < 30  # not from the start
        assert second.scans.hits(rec.result["run_id"]) == full
        assert rec.result["scanned"] == 30
        await second.stop()
    finally:
        second.close()


async def test_scan_cancel_leaves_no_completed_run(eng: EngineContext, reader: Reader) -> None:
    seed_universe(eng, 20)
    reader.block_at = 10
    tid = await start(eng, body())
    await reader.reached_block()
    eng.queue.cancel(tid)
    reader.go.set()
    rec = await finished(eng, tid)
    assert rec.state is TaskState.CANCELLED
    assert reader.reads <= 16  # stopped at the batch boundary, not at the end
    assert eng.scans.list_runs() == []
    assert eng.app_db.execute("SELECT 1 FROM audit_log WHERE kind = 'scan'") == []
    assert eng.rm.snapshot()["active"] == []


async def test_scan_pause_holds_and_resumes(eng: EngineContext, reader: Reader) -> None:
    seed_universe(eng, 20)
    reader.block_at = 10
    tid = await start(eng, body())
    await reader.reached_block()
    eng.queue.pause(tid)
    reader.go.set()
    await wait_state(eng, tid, TaskState.PAUSED)
    assert reader.reads == 16  # the batch in flight finished, then it held
    await asyncio.sleep(0.1)
    assert reader.reads == 16 and eng.scans.list_runs() == []
    assert eng.rm.snapshot()["active"] == []  # a paused scan holds no memory
    eng.queue.resume(tid)
    rec = await finished(eng, tid)
    assert rec.state is TaskState.COMPLETED and rec.result is not None
    assert rec.result["scanned"] == 20 and reader.reads == 20


async def test_scan_shrinks_batch_under_pressure(
    eng: EngineContext, states: list[dict[str, Any]]
) -> None:
    seed_universe(eng, 12)
    eng.rm.on_pressure(PressureState.ELEVATED)
    rec = await finished(eng, await start(eng, body()))
    assert rec.state is TaskState.COMPLETED
    assert [s["next_index"] for s in states] == [4, 8, 12]  # 8 halved
    assert any("halved" in n for n in rec.notes)
    # and a profile with smaller batches shrinks it in proportion
    states.clear()
    eng.rm.on_pressure(PressureState.NORMAL)
    eng.rm.set_profile(dataclasses.replace(PROFILES["economy"], batch_rows=1000))
    eng.rm.on_pressure(PressureState.ELEVATED)
    await finished(eng, await start(eng, body()))
    assert [s["next_index"] for s in states] == [4, 8, 12]


async def test_halved_note_only_when_a_batch_was_reduced(
    eng: EngineContext, reader: Reader
) -> None:
    # pressure arrives while the only batch is running at full size: no batch was reduced
    seed_universe(eng, 8)
    reader.block_at = 3
    tid = await start(eng, body())
    await reader.reached_block()
    eng.rm.on_pressure(PressureState.ELEVATED)
    reader.go.set()
    rec = await finished(eng, tid)
    assert rec.state is TaskState.COMPLETED
    assert not any("halved" in n for n in rec.notes)


async def test_checkpoint_saves_the_hit_list_only_every_few_batches(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_universe(eng, 30)  # four batches
    monkeypatch.setattr(scan_task, "SAVE_EVERY", 3)
    stored: list[int] = []
    real = TaskContext.checkpoint

    async def checkpoint(self: TaskContext, state: dict[str, Any], **kw: Any) -> None:
        await real(self, state, **kw)
        row = eng.app_db.execute(
            "SELECT checkpoint FROM tasks WHERE id = ?", (self._run.id,)
        )[0]["checkpoint"]
        stored.append(json.loads(row)["next_index"] if row else 0)

    monkeypatch.setattr(TaskContext, "checkpoint", checkpoint)
    rec = await finished(eng, await start(eng, body()))
    assert rec.state is TaskState.COMPLETED
    # what is on disk after each of the four batches: the third and the last are saved
    assert stored == [0, 0, 24, 30]


async def test_scan_run_persists_hits_and_prunes_to_ten(eng: EngineContext) -> None:
    ids = seed_universe(eng, 3)
    late = add_instrument(eng, "LATE")  # its last bar is 4 days before the others'
    seed_bars(eng, late, "1D", "alpaca", 96, step=DAY, t0=T0)
    created = []
    for _ in range(12):
        rec = await finished(eng, await start(eng, body()))
        assert rec.state is TaskState.COMPLETED and rec.result is not None
        created.append(rec.result["run_id"])
    kept = run_ids(eng)
    assert kept == created[::-1][:10]  # newest first, the oldest two pruned
    for old in created[:2]:
        assert eng.scans.get_run(old) is None and eng.scans.hits(old) == []
        assert eng.app_db.execute("SELECT 1 FROM scan_skipped WHERE run_id = ?", (old,)) == []
    newest = eng.scans.get_run(created[-1])
    assert newest is not None
    assert newest.definitions_version == "2f" and newest.status == "completed"
    assert newest.matched == 4 and newest.scanned == 4 and newest.skipped_count == 0
    assert newest.config["conditions"][0]["feature"] == "ret_5"
    assert newest.config["sort"] == "ret_5"
    assert any("recommendations" in n for n in newest.notes)
    hits = {h["symbol"]: h for h in eng.scans.hits(created[-1])}
    assert set(hits) == {"S000", "S001", "S002", "LATE"}
    assert hits["LATE"]["caveats"]["stale_bars"] == 4
    assert hits["LATE"]["features"]["stale_bars"] == 4
    assert hits["S000"]["caveats"] == {
        "flagged_bars": 0, "stale_bars": 0, "provisional": False,
        "volume_scope": "consolidated", "last_ts": T0 + 99 * DAY,
    }  # fmt: skip
    assert hits["LATE"]["caveats"]["last_ts"] == T0 + 95 * DAY
    assert [h["symbol"] for h in eng.scans.hits(created[-1])] == ["S000", "S001", "S002", "LATE"]
    # the audit rows carry counts only
    rows = eng.app_db.execute("SELECT action, target, detail FROM audit_log WHERE kind = 'scan'")
    assert len(rows) == 12
    detail = json.loads(rows[-1]["detail"])
    assert set(detail) == {"run_id", "matched", "scanned", "skipped"} and detail["matched"] == 4
    assert all(i not in json.dumps(detail) for i in ("S000", "LATE"))
    assert len(ids) == 3


async def test_stale_bars_follow_the_session_filter(eng: EngineContext) -> None:
    """A regular-session scan measures staleness against the newest *regular* bar, so the
    post-market bars stored for one instrument do not make every row look stale."""
    half_hour = HOUR // 2
    plain = add_instrument(eng, "PLAIN")
    ext = add_instrument(eng, "EXT")
    for iid in (plain, ext):
        seed_bars(eng, iid, "30m", "alpaca", 100, step=half_hour, t0=T0)
    seed_bars(  # 8 post-market bars after the last regular one
        eng, ext, "30m", "alpaca", 8, step=half_hour, t0=T0 + 100 * half_hour, session="post"
    )
    cond = [{"feature": "rsi", "op": ">=", "value": 0}]

    async def stale(sessions: str) -> dict[str, Any]:
        b = body(cond, tf="30m", sessions=sessions)
        rec = await finished(eng, await start(eng, b))
        assert rec.state is TaskState.COMPLETED and rec.result is not None
        return {
            h["symbol"]: h["caveats"]["stale_bars"] for h in eng.scans.hits(rec.result["run_id"])
        }

    assert await stale("regular") == {"PLAIN": 0, "EXT": 0}
    assert await stale("all") == {"PLAIN": 8, "EXT": 0}  # with every session, PLAIN is behind


async def test_results_capped_at_500_sorted_nulls_last(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan_task, "MAX_HITS", 10)
    seed_universe(eng, 8, 150)  # these share the benchmark's dates
    seed_universe(eng, 4, 150, t0=T0 + 400 * DAY, prefix="X")  # no common dates: null
    bench = add_instrument(eng, "BENCH")
    seed_bars(eng, bench, "1D", "alpaca", 150, step=DAY, t0=T0, base=300.0)
    b = body(sort="corr_change", benchmark_id=bench)
    rec = await finished(eng, await start(eng, b))
    assert rec.state is TaskState.COMPLETED and rec.result is not None
    run = eng.scans.get_run(rec.result["run_id"])
    assert run is not None and run.matched == 13
    hits = eng.scans.hits(run.id)
    assert len(hits) == 10  # at most the cap are kept
    values = [h["features"]["corr_change"] for h in hits]
    known = [v for v in values if v is not None]
    assert len(known) == 8 and values[:8] == known  # numbers first, nulls last
    assert known == sorted(known, reverse=True)
    assert all(v is None for v in values[8:])
    assert any("10 of 13" in n for n in run.notes)
    assert [h["symbol"] for h in hits[8:]] == [
        "BENCH",
        "X000",
    ]  # the benchmark has no self-correlation


async def test_below_condition_sorts_lowest_first_and_cap_keeps_the_lowest(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan_task, "MAX_HITS", 5)
    monkeypatch.setattr(scan_task, "DEFAULT_BATCH", 3)  # the cap is applied across batches
    seed_universe(eng, 8)  # the 5-bar return falls from S000 to S007
    b = body([{"feature": "ret_5", "op": "<=", "value": 100}])
    rec = await finished(eng, await start(eng, b))
    assert rec.state is TaskState.COMPLETED and rec.result is not None
    run = eng.scans.get_run(rec.result["run_id"])
    assert run is not None and run.matched == 8
    assert run.config["sort"] == "ret_5" and run.config["sort_dir"] == "asc"
    hits = eng.scans.hits(run.id)
    assert [h["symbol"] for h in hits] == ["S007", "S006", "S005", "S004", "S003"]
    values = [h["features"]["ret_5"] for h in hits]
    assert values == sorted(values)
    # the same question with `>=` keeps the highest, highest first
    up = body([{"feature": "ret_5", "op": ">=", "value": -100}])
    rec = await finished(eng, await start(eng, up))
    assert rec.result is not None
    run = eng.scans.get_run(rec.result["run_id"])
    assert run is not None and run.config["sort_dir"] == "desc"
    assert [h["symbol"] for h in eng.scans.hits(run.id)] == ["S000", "S001", "S002", "S003", "S004"]


def test_merge_keeps_the_most_extreme_500_of_many() -> None:
    def hit(i: int, v: float | None) -> dict[str, Any]:
        return {"instrument_id": i, "symbol": f"S{i:04d}", "features": {"rsi": v}, "caveats": {}}

    # 700 matches arriving in batches of 8, values 700 down to 1, two nulls among them
    rows = [hit(i, None if i in (3, 650) else float(700 - i)) for i in range(700)]
    for desc in (False, True):
        kept: list[dict[str, Any]] = []
        for k in range(0, len(rows), 8):
            kept = scan_task.merge_hits(kept, rows[k : k + 8], "rsi", desc)
        values = [h["features"]["rsi"] for h in kept]
        assert len(kept) == scan.MAX_HITS == 500
        finite = sorted(float(700 - i) for i in range(700) if i not in (3, 650))
        assert values == (finite[::-1][:500] if desc else finite[:500])  # nulls never kept here


async def submit(ctx: EngineContext, b: ScanBody) -> scan_task.ScanStarted:
    params = await asyncio.to_thread(scan_task.prepare, ctx, b)
    return scan_task.submit_scan(ctx, params)


async def test_second_scan_request_reuses_only_the_same_question(
    eng: EngineContext, reader: Reader
) -> None:
    seed_universe(eng, 20)
    reader.block_at = 3
    first = await submit(eng, body())
    assert (first.reused, first.resumed) == (False, False)
    await reader.reached_block()
    # the same question once resolved (the default sort is the first condition's feature)
    same = await submit(eng, body(sort="ret_5"))
    assert (same.task_id, same.reused, same.resumed) == (first.task_id, True, False)
    other = body([{"feature": "rsi", "op": ">=", "value": 10}])
    with pytest.raises(scan_task.ScanBusy) as err:
        await submit(eng, other)
    assert err.value.message == "A scan is already running, so this one was not started."
    assert err.value.status == 409 and err.value.code == "scan.busy" and err.value.hint
    assert len(eng.queue.active(scan_task.SCAN_TASK)) == 1
    eng.queue.pause(first.task_id)  # a paused scan is still the active one
    reader.go.set()
    await wait_state(eng, first.task_id, TaskState.PAUSED)
    with pytest.raises(scan_task.ScanBusy):  # not resumed for a different question
        await submit(eng, other)
    assert eng.queue.get(first.task_id).state is TaskState.PAUSED
    again = await submit(eng, body())  # the same question resumes it
    assert (again.task_id, again.reused, again.resumed) == (first.task_id, True, True)
    rec = await finished(eng, first.task_id)
    assert rec.state is TaskState.COMPLETED
    fresh = await submit(eng, other)
    assert fresh.task_id != first.task_id and not fresh.reused and not fresh.resumed
    await finished(eng, fresh.task_id)


async def test_resume_refused_while_another_scan_is_active(
    eng: EngineContext, reader: Reader
) -> None:
    seed_universe(eng, 20)
    reader.block_at = 2
    first = await submit(eng, body())
    await reader.reached_block()
    params = await asyncio.to_thread(scan_task.prepare, eng, body())
    # a second scan can only come from a restart (an interrupted one): made directly here
    second = eng.queue.submit(scan_task.SCAN_TASK, params, "background", scan_task.ESTIMATE)
    eng.queue.pause(second)
    with pytest.raises(scan_task.ScanBusy):
        scan_task.check_resumable(eng, second)
    eng.queue.cancel(second)
    scan_task.check_resumable(eng, first.task_id)  # the only active one itself is fine
    scan_task.check_resumable(eng, "not-a-scan-id-is-left-to-the-queue")
    reader.go.set()
    await finished(eng, first.task_id)
    scan_task.check_resumable(eng, second)  # nothing else active now


async def test_scan_shutdown_within_budget(
    paths: DataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    try:
        await ctx.start()
        reader = Reader(ctx, monkeypatch)
        seed_universe(ctx, 40, 80)
        reader.sleep_s = 0.1  # 4 s if left alone
        tid = await start(ctx, body())
        async with asyncio.timeout(10):
            while reader.reads < 3:
                await asyncio.sleep(0.01)
        started = time.monotonic()
        await ctx.stop()
        state = ctx.queue.get(tid).state
        ctx.close()
        elapsed = time.monotonic() - started
    finally:
        ctx.close()
    assert elapsed <= 3.0
    assert state is TaskState.INTERRUPTED
    assert reader.reads < 40


async def test_scan_does_not_leak_lease(eng: EngineContext, reader: Reader) -> None:
    seed_universe(eng, 10)
    done = await finished(eng, await start(eng, body()))
    assert done.state is TaskState.COMPLETED
    assert eng.rm.snapshot()["active"] == [] and eng.rm.snapshot()["used_mb"] == 0
    reader.reads = 0
    reader.block_at = 3
    tid = await start(eng, body())
    await reader.reached_block()
    eng.queue.cancel(tid)
    reader.go.set()
    await finished(eng, tid)
    assert eng.rm.snapshot()["active"] == [] and eng.rm.snapshot()["used_mb"] == 0


async def test_scan_failure_is_plain_and_writes_nothing(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_universe(eng, 3)

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("disk exploded")

    monkeypatch.setattr(eng.analysis, "read_latest", boom)
    # an unreadable instrument is skipped with a reason, it does not fail the whole scan
    rec = await finished(eng, await start(eng, body()))
    assert rec.state is TaskState.COMPLETED and rec.result is not None
    assert rec.result["scanned"] == 0 and rec.result["skipped"] == 3
    reasons = {s["reason"] for s in eng.scans.skipped(rec.result["run_id"])}
    assert reasons == {"The bars could not be read."}


def test_defaults_are_the_documented_ones() -> None:
    assert scan_task.DEFAULT_BATCH == 8 and scan.MAX_HITS == 500 and scan.MAX_UNIVERSE == 2000
    assert scan.DEFINITIONS_VERSION == "2f"
