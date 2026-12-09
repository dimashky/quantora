# Resource management

Source: design §3 and §4.

## Detection
`HardwareDetector` runs once at startup. It requires `hw.optional.arm64 == 1`; on Intel the app refuses to start. It reads unified memory, chip, P and E core counts, GPU cores, macOS version and free disk.

## Monitoring (every 2 s, WS `system.metrics`)
Memory-pressure level, swap and its 60 s change, compressed and wired memory, system CPU, per-process `phys_footprint` (the figure Activity Monitor shows; budgets use it, not RSS), the top 5 processes, best-effort GPU utilisation, and data-folder size and free disk every 60 s.

## Pressure state machine
Starting thresholds, calibrated in M7. The static kernel level alone is never a trigger. The machine reacts to rates of change, and headroom only sizes budgets.

| State | Enter | Leave | Effect |
|---|---|---|---|
| Normal | | | Profile limits |
| Elevated | level >= 2 and any of: swap +256 MB/60 s, compressed +512 MB/60 s, pageouts > 500/s, for 3 samples | 8 calm samples | Background concurrency 1; `batch_rows` halved |
| Critical | level 4 for 2 samples, or swap +1 GB/60 s, or pageouts > 2,000/s for 10 s | 8 samples below threshold | No new background leases; running leases shrink and hold at their next checkpoint; UI banner |

## Profiles
| | Economy | Balanced | Performance |
|---|---|---|---|
| Suggested RAM | <= 16 GB | < 24 GB | >= 24 GB |
| DuckDB memory / threads | 1 GB / 2 | 2 GB / 4 | 3 GB / 6 |
| Engine budget (phys_footprint) | 2.5 GB | 3 GB | 4 GB |
| Headroom | 5 GB | 5.5 GB | 7.5 GB |
| `batch_rows` | 50k | 100k | 250k |
| Background concurrency | 1 | 2 | 3 |
| Analysis cache cap (stored bytes, LRU) | 512 MiB | 1 GiB | 2 GiB |
| Interactive analysis ceiling (uncached bar rows) | 50k | 100k | 250k |
| Model slots / idle unload (Phase 3) | 1 / immediately | 1-2 / 2 min | 2-3 / 10 min |
| Default forecast samples (Phase 3) | 10 | 20 | 50 |

The user can override the profile. A change applies at the next lease, and DuckDB settings change only between queries. The pressure state always overrides the profile.

## Leases
`async with rm.lease(ResourceEstimate(memory_mb, kind, priority)) as lease:` exposes `batch_rows`, `should_yield()` and `shrink_events`. A lease is granted when `used + estimate <= budget` and pressure allows it. An estimate above the whole budget fails fast with a plain explanation. Reduced batches or holds are recorded in the task `notes` and shown in the UI.

## Background tasks
asyncio scheduler with priorities interactive > background > maintenance, a bounded thread pool for blocking work, and a cooperative `CancelToken` checked at page boundaries. States: `queued`, `waiting_resources`, `running`, `paused`, `completed`, `failed`, `cancelled`, `interrupted`. Tasks persist in SQLite, and running tasks become `interrupted` after a restart. Progress events are limited to 4 per second per task. Phase 1 types: `sync_bars`, `import_file`, `export_bars`, `refresh_symbol_universe`, `validate_dataset`. Phase 2A.1 adds `compute_analysis`.

## Analysis work
Source: `engine/quantora_engine/analysis/task.py`, [ANALYSIS.md](ANALYSIS.md).
- **Interactive ceiling.** `/analysis/series` plans first (a DuckDB hash scan, no bars moved). When the stale chunks times 4,096 rows are at or under `interactive_ceiling_rows(profile)` (the profile's `batch_rows`: 50k, 100k, 250k), it computes inline under an interactive lease, which never shrinks or holds under pressure. Above it, the route first computes up to the ceiling inline (rolling chunks that turn out to be valid are refined for free), and answers `202 {task_id}` only if chunks remain stale: it then checks the background lease against the whole budget (an immediate 422 if it can never fit). A repeat of a request whose own `compute_analysis` task is still active returns that task id with no inline work. A request fully served from cache never counts against the ceiling.
- **`compute_analysis` task.** Background priority, deduplicated on its exact request (an active task with the same parameters is reused). It plans once, then computes `lease.batch_rows // 4096` chunks per batch (12 on Economy, halved under elevated pressure), and publishes `analysis.updated` when it computed anything. Completed chunks are its checkpoint: an interrupted task plans again and finds them valid.
- **Lease estimate.** `batch_rows x (6 input columns + output columns) x 8 bytes x 4`, never under 32 MB.
- **Checkpoint granularity.** The task checkpoints once per batch. Pause and pressure holds therefore take effect at the end of the current batch (at most about 12 chunks on Economy); the cancel token is also polled before every chunk, so cancel and shutdown stop within one chunk. Ruling R5 in `docs/superpowers/rulings/2026-12-05-phase2a1-engine-rulings.md`.
- **Cache cap.** The cap counts stored payload and state bytes. Past it, the least recently used chunks are evicted down to 90% of the cap.

## Scanner work
Source: `engine/quantora_engine/analysis/scan_task.py`, [ANALYSIS.md](ANALYSIS.md#scanner-phase-2f).
- **`scan_run` task.** Background priority, one at a time (a request asking the same question returns the active task; a different one is refused with `scan.busy`). It holds one 32 MB lease for the run (one batch's bars and numbers are far smaller) and, before every batch, reads `lease.batch_rows` against the profile's `batch_rows`: a batch is 8 instruments at the normal size and 4 under elevated pressure (halved with the lease; the task notes record that pressure was seen), never fewer than 1.
- **Memory.** Within a batch the instruments are read and turned into numbers one at a time, so one instrument's latest 400 bars are resident, never the universe. What grows with the universe is the hit list only, capped at 500 rows during the run (best by the sort feature), so the checkpoint state (index, counts, the best hits, skipped reasons) stays small. A 2,000-instrument universe holds the same bars in memory as a 20-instrument one. Benchmarks: see [HARDWARE.md](HARDWARE.md). `engine/bench/phase2_workload.py` (500 instruments, 5 years of 1D) measured a full scan at 4.7 to 4.8 s on Economy with a peak footprint of 198 to 371 MiB, and the scan, a chart workload and interactive requests together at a peak of 612 to 1,101 MiB against the 2,560 MiB budget; interactive requests during the scan took a median of 1.04 to 1.28 times their solo time (numbers and caveats in HARDWARE.md).
- **Checkpoint, pause, cancel, shutdown.** One checkpoint per batch saves `next_index`, `hits`, `matched`, `scanned` and `skipped`; pause, cancel and pressure holds take effect there. The cancel token is also checked between instruments, so cancel and shutdown stop within one instrument; an instrument interrupted by the stop is not counted, so a resumed scan reads it again. A resumed scan continues from the checkpoint over the same instrument list (resolved once, when the scan was requested) and gives the same hits as an uninterrupted one. Only a finished scan writes a run (in one transaction with the pruning to 10 runs and the audit row), so a stopped scan leaves no partial result. Offline mode does not matter: a scan never uses the network.


## Model pool (phase 3A)

| | Economy | Balanced | Performance |
|---|---|---|---|
| Model budget | 3072 MB | 4096 MB | 6144 MB |
| Resident slots | 1 | 2 | 3 |
| Idle unload | immediate | 120 s | 600 s |
| Default samples | 10 | 20 | 50 |
| Sample batch | 1 | 1 | 1 |

The sample batch is 1 on every profile. `SAMPLE_BATCH` in `engine/quantora_engine/models/sizing.py` is that cap. MPS peaks at batch 5 and batch 10 for short contexts exceed the profile budgets (`engine/bench/results/phase3b/spike2_memory.json`). A model lease is not counted against background concurrency. Elevated allows one resident model; Critical allows none new.
