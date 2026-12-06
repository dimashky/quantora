"""Phase 2A.1 spikes (Task 0): kernel speed, ATTACH concurrency, cache-hash cost.

    cd engine && uv run python bench/analysis_spikes.py kernels
    cd engine && uv run python bench/analysis_spikes.py attach
    cd engine && uv run python bench/analysis_spikes.py hash
    cd engine && uv run python bench/analysis_spikes.py fingerprint   # Task 6: the real hash

Each subcommand prints one result line. Everything runs in a temporary folder, offline,
and never touches the real Quantora data.
"""

import argparse
import tempfile
import threading
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

N = 2_600_000
CHUNK = 4_096
EMA_N = 20
RSI_N = 14
BUDGET_KERNELS_S = 8.0
BUDGET_HASH_MS = 5.0


def _series(n: int) -> list[float]:
    rng = np.random.default_rng(7)
    return (100.0 + np.cumsum(rng.normal(0.0, 0.5, n))).tolist()


# --- kernels: each takes (values, state) and returns (ema_out, rsi_out, state) -------------
# State is (ema, prev, avg_gain, avg_loss); fixed operation order so pieces match one shot.


def loop_list(
    xs: list[float], st: tuple[float, float, float, float]
) -> tuple[list[float], list[float], tuple[float, float, float, float]]:
    a = 2.0 / (EMA_N + 1)
    ema, prev, ag, al = st
    eo = [0.0] * len(xs)
    ro = [0.0] * len(xs)
    k = 1.0 / RSI_N
    for i, x in enumerate(xs):
        ema = ema + a * (x - ema)
        d = x - prev
        prev = x
        g = d if d > 0.0 else 0.0
        l_ = -d if d < 0.0 else 0.0
        ag = ag + k * (g - ag)
        al = al + k * (l_ - al)
        eo[i] = ema
        ro[i] = 100.0 if al == 0.0 else 100.0 - 100.0 / (1.0 + ag / al)
    return eo, ro, (ema, prev, ag, al)


def loop_numpy(
    xs: np.ndarray, st: tuple[float, float, float, float]
) -> tuple[np.ndarray, np.ndarray, tuple[float, float, float, float]]:
    a = 2.0 / (EMA_N + 1)
    ema, prev, ag, al = st
    eo = np.empty(len(xs))
    ro = np.empty(len(xs))
    k = 1.0 / RSI_N
    for i in range(len(xs)):
        x = float(xs[i])
        ema = ema + a * (x - ema)
        d = x - prev
        prev = x
        g = d if d > 0.0 else 0.0
        l_ = -d if d < 0.0 else 0.0
        ag = ag + k * (g - ag)
        al = al + k * (l_ - al)
        eo[i] = ema
        ro[i] = 100.0 if al == 0.0 else 100.0 - 100.0 / (1.0 + ag / al)
    return eo, ro, (ema, prev, ag, al)


def pandas_ewm(xs: np.ndarray) -> tuple[pd.Series, pd.Series]:
    s = pd.Series(xs)
    ema = s.ewm(alpha=2.0 / (EMA_N + 1), adjust=False).mean()
    d = s.diff()
    gain = d.clip(lower=0.0)
    loss = (-d).clip(lower=0.0)
    ag = gain.ewm(alpha=1.0 / RSI_N, adjust=False).mean()
    al = loss.ewm(alpha=1.0 / RSI_N, adjust=False).mean()
    return ema, 100.0 - 100.0 / (1.0 + ag / al)


def spike_kernels() -> int:
    xs = _series(N)
    arr = np.array(xs)
    st0 = (xs[0], xs[0], 0.0, 0.0)

    t = time.perf_counter()
    le, lr, _ = loop_list(xs, st0)
    t_list = time.perf_counter() - t

    t = time.perf_counter()
    ne, nr, _ = loop_numpy(arr, st0)
    t_np = time.perf_counter() - t

    t = time.perf_counter()
    pandas_ewm(arr)
    t_pd = time.perf_counter() - t

    # chunked with carried state
    ce: list[float] = []
    cr: list[float] = []
    st = st0
    for i in range(0, N, CHUNK):
        e, r, st = loop_list(xs[i : i + CHUNK], st)
        ce += e
        cr += r
    list_exact = ce == le and cr == lr
    nce = np.empty(N)
    ncr = np.empty(N)
    st = st0
    for i in range(0, N, CHUNK):
        e2, r2, st = loop_numpy(arr[i : i + CHUNK], st)
        nce[i : i + CHUNK] = e2
        ncr[i : i + CHUNK] = r2
    np_exact = bool(np.array_equal(nce, ne) and np.array_equal(ncr, nr))
    cross = bool(np.array_equal(np.array(le), ne) and np.array_equal(np.array(lr), nr))

    times = {"python_loop": t_list, "numpy_scalar_loop": t_np, "pandas_ewm": t_pd}
    exact = {"python_loop": list_exact, "numpy_scalar_loop": np_exact}
    ok = [k for k in exact if exact[k]]
    best = min(ok, key=lambda k: times[k]) if ok else "none"
    # One pass above runs EMA + two Wilder recurrences (RSI). Nine indicators need about
    # EMA x1, RSI (2), MACD (3 EMAs), ATR (1) = 7 recurrences, i.e. 7/3 of one pass.
    est = times[best] * 7.0 / 3.0 if ok else float("inf")
    print(
        f"kernels n={N} chunk={CHUNK} "
        + " ".join(f"{k}={v:.2f}s" for k, v in times.items())
        + f" chunk_exact(list={list_exact},numpy={np_exact}) list_eq_numpy={cross}"
        + f" best={best} est_nine_indicators={est:.2f}s budget={BUDGET_KERNELS_S:.0f}s"
        + (" OK" if est <= BUDGET_KERNELS_S else " FAIL")
    )
    real = real_kernels()
    return 0 if est <= BUDGET_KERNELS_S and ok and real == 0 else 1


def real_kernels() -> int:
    """Time the shipped recursive kernels over N bars, in CHUNK-row pieces with carried state."""
    from quantora_engine.analysis.kernels import KernelInput, run_kernel
    from quantora_engine.analysis.registry import Spec, validate_specs

    rng = np.random.default_rng(7)
    close = 100.0 + np.cumsum(rng.normal(0.0, 0.5, N))
    x = KernelInput(
        ts=np.arange(N, dtype=np.int64) * 60_000,
        high=close + 0.3,
        low=close - 0.3,
        close=close,
        volume=rng.uniform(1.0, 1000.0, N),
        volume_missing=np.zeros(N, dtype=np.bool_),
        anchor=np.arange(N, dtype=np.int64) // 390,
        periods_per_year=252.0 * 390,
    )
    specs = validate_specs(
        [Spec(id=i) for i in ("ema", "rsi", "macd", "atr", "obv", "vwap")], tf="1m"
    )
    t = time.perf_counter()
    for rs in specs:
        state = None
        for i in range(0, N, CHUNK):
            sub = KernelInput(
                *(
                    a[i : i + CHUNK]
                    for a in (x.ts, x.high, x.low, x.close, x.volume, x.volume_missing, x.anchor)
                ),
                x.periods_per_year,
            )
            _, state = run_kernel(rs, sub, state)
    total = time.perf_counter() - t
    print(
        f"real_kernels n={N} chunk={CHUNK} ema+rsi+macd+atr+obv+vwap={total:.2f}s "
        f"budget={BUDGET_KERNELS_S:.0f}s " + ("OK" if total <= BUDGET_KERNELS_S else "FAIL")
    )
    return 0 if total <= BUDGET_KERNELS_S else 1


def _open(path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(
        str(path),
        config={"autoinstall_known_extensions": False, "autoload_known_extensions": False},
    )


def spike_attach() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        conn = _open(base / "market.duckdb")
        conn.execute("CREATE TABLE bars (ts BIGINT, close DOUBLE)")
        conn.execute(f"ATTACH '{base / 'cache.duckdb'}' AS cache")
        conn.execute("CREATE TABLE cache.chunks (k BIGINT, v DOUBLE)")
        conn.execute("SET memory_limit = '1GB'")
        errors: list[BaseException] = []
        barrier = threading.Barrier(2)

        def work(sql: str) -> None:
            try:
                cur = conn.cursor()
                barrier.wait(timeout=10)
                cur.execute("BEGIN")
                for i in range(2000):
                    cur.execute(sql, [i, float(i)])
                time.sleep(0.2)  # hold both transactions open together
                cur.execute("COMMIT")
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        ths = [
            threading.Thread(target=work, args=("INSERT INTO bars VALUES (?, ?)",)),
            threading.Thread(target=work, args=("INSERT INTO cache.chunks VALUES (?, ?)",)),
        ]
        for th in ths:
            th.start()
        for th in ths:
            th.join(30)
        nb = conn.execute("SELECT count(*) FROM bars").fetchone()
        nc = conn.execute("SELECT count(*) FROM cache.chunks").fetchone()
        limit = conn.cursor().execute("SELECT current_setting('memory_limit')").fetchone()
        conn.close()
        shared = limit is not None and str(limit[0]).startswith("953")  # 1GB, as set
        ok = not errors and nb == (2000,) and nc == (2000,) and shared
        print(
            f"attach errors={[repr(e) for e in errors]} bars={nb[0] if nb else None} "
            f"cache_chunks={nc[0] if nc else None} "
            f"memory_limit_via_cursor={limit[0] if limit else None} " + ("OK" if ok else "FAIL")
        )
        return 0 if ok else 1


def spike_hash() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        conn = _open(Path(tmp) / "market.duckdb")
        conn.execute(
            "CREATE TABLE bars (ts BIGINT, open DOUBLE, high DOUBLE, low DOUBLE, "
            "close DOUBLE, volume DOUBLE)"
        )
        conn.execute(
            f"""INSERT INTO bars SELECT i * 60000, 100 + i % 97 * 0.1, 101 + i % 89 * 0.1,
                99 + i % 83 * 0.1, 100 + i % 79 * 0.1, 1000 + i % 71 FROM range({N}) t(i)"""
        )
        conn.execute("CHECKPOINT")
        # ts is ordered on disk; time a spread of spans across the table, cold-ish then warm.
        spans = range(0, N, CHUNK)
        sample = list(spans)[:: max(1, len(spans) // 100)]
        sql = (
            "SELECT bit_xor(hash(ts, open, high, low, close, volume)) FROM bars "
            "WHERE ts >= ? AND ts < ?"
        )
        durs = []
        for s in sample:
            t = time.perf_counter()
            conn.execute(sql, [s * 60000, (s + CHUNK) * 60000]).fetchone()
            durs.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        total = conn.execute(
            "SELECT bit_xor(hash(ts, open, high, low, close, volume)) FROM bars"
        ).fetchone()
        full_ms = (time.perf_counter() - t) * 1000
        med = float(np.median(durs))
        p95 = float(np.percentile(durs, 95))
        print(
            f"hash rows={N} spans_sampled={len(durs)} per_span_ms median={med:.2f} p95={p95:.2f} "
            f"max={max(durs):.2f} full_scan_ms={full_ms:.0f} "
            f"hash={total[0] if total else None} budget={BUDGET_HASH_MS:.0f}ms "
            + ("OK" if med <= BUDGET_HASH_MS else "FAIL")
        )
        conn.close()
        return 0 if med <= BUDGET_HASH_MS else 1


def spike_fingerprint() -> int:
    """The real `input_hashes` (split-adjusted, sessions-filtered rows plus data_issues) per
    4,096-bar span on 2.6M 1m bars with three splits and 2,000 issues."""
    from importlib import resources

    from quantora_engine.analysis import fingerprint as fp
    from quantora_engine.analysis.chunks import chunk_span_ms, chunk_starts
    from quantora_engine.data.bars import read_bars
    from quantora_engine.store.duckdb import MarketDB

    migrations = Path(str(resources.files("quantora_engine.store") / "migrations" / "market"))
    t0 = 1_500_000_000_000 - 1_500_000_000_000 % 60_000
    with tempfile.TemporaryDirectory() as tmp:
        db = MarketDB.open(Path(tmp) / "market.duckdb", Path(tmp) / "tmp", migrations)

        def seed(conn: duckdb.DuckDBPyConnection) -> None:
            conn.execute(
                "INSERT INTO instruments (symbol, asset_class, provider, provider_symbol) "
                "VALUES ('SYN', 'equity', 'alpaca', 'SYN')"
            )
            conn.execute(
                f"""INSERT INTO bars SELECT 1, '1m', 'alpaca',
                    make_timestamp(({t0} + i * 60000) * 1000)::TIMESTAMPTZ,
                    100 + i % 97 * 0.1, 101 + i % 89 * 0.1, 99 + i % 83 * 0.1,
                    100 + i % 79 * 0.1, 1000 + i % 71, NULL, NULL, NULL,
                    CASE WHEN i % 5 = 0 THEN 'pre' ELSE 'regular' END, now()
                    FROM range({N}) t(i)"""
            )
            for days, ratio in ((300, 2.0), (900, 4.0), (1500, 3.0)):
                conn.execute(
                    "INSERT INTO corporate_actions VALUES (1, "
                    "(make_timestamp(? * 1000)::TIMESTAMPTZ)::DATE, 'split', ?, NULL, 'alpaca')",
                    [t0 + days * 86_400_000, ratio],
                )
            conn.execute(
                f"""INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end,
                    kind) SELECT 1, '1m', 'alpaca',
                    make_timestamp(({t0} + i * 1300 * 60000) * 1000)::TIMESTAMPTZ,
                    make_timestamp(({t0} + (i * 1300 + 3) * 60000) * 1000)::TIMESTAMPTZ,
                    'outlier' FROM range(2000) t(i)"""
            )

        db.write(seed)
        db.checkpoint(timeout=30)
        starts = chunk_starts(t0, t0 + (N - 1) * 60_000, "1m")
        span = chunk_span_ms("1m")
        sample = starts[:: max(1, len(starts) // 100)]
        line = []
        ok = True
        for sessions in ("all", "regular"):
            fp.input_hashes(db, 1, "1m", "alpaca", "split", sessions, sample[:1])  # warm
            durs = []
            for s in sample:
                t = time.perf_counter()
                got = fp.input_hashes(db, 1, "1m", "alpaca", "split", sessions, [s])
                durs.append((time.perf_counter() - t) * 1000)
                assert got[s][1] > 0
            page_durs = []
            for s in sample[:30]:
                page = read_bars(db, 1, "1m", "alpaca", start=s, end=s + span - 1,
                                 sessions=sessions, adjust="split")  # fmt: skip
                t = time.perf_counter()
                got_p = fp.page_input_hash(db, page, 1, "1m", "alpaca", "split", sessions, s)
                page_durs.append((time.perf_counter() - t) * 1000)
                assert got_p == fp.input_hashes(db, 1, "1m", "alpaca", "split", sessions, [s])[s]
            t = time.perf_counter()
            whole = fp.input_hashes(db, 1, "1m", "alpaca", "split", sessions, starts)
            whole_ms = (time.perf_counter() - t) * 1000
            assert sum(n for _, n in whole.values()) == (N if sessions == "all" else N * 4 // 5)
            med = float(np.median(durs))
            ok = ok and med <= BUDGET_HASH_MS
            line.append(
                f"sessions={sessions} per_span_ms median={med:.2f} "
                f"p95={float(np.percentile(durs, 95)):.2f} max={max(durs):.2f} "
                f"all_{len(starts)}_spans_one_call_ms={whole_ms:.0f} "
                f"({whole_ms / len(starts):.3f} ms/span) "
                f"page_recheck_ms median={float(np.median(page_durs)):.2f}"
            )
        db.close()
        print(
            f"fingerprint rows={N} splits=3 issues=2000 spans_sampled={len(sample)} "
            + " | ".join(line)
            + f" budget={BUDGET_HASH_MS:.0f}ms "
            + ("OK" if ok else "FAIL")
        )
        return 0 if ok else 1


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("spike", choices=["kernels", "attach", "hash", "fingerprint"])
    args = p.parse_args()
    return {
        "kernels": spike_kernels,
        "attach": spike_attach,
        "hash": spike_hash,
        "fingerprint": spike_fingerprint,
    }[args.spike]()


if __name__ == "__main__":
    raise SystemExit(main())
