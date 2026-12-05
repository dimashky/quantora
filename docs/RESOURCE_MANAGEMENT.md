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
| Analysis cache cap (disk) | 512 MB | 1 GB | 2 GB |
| Model slots / idle unload (Phase 3) | 1 / immediately | 1-2 / 2 min | 2-3 / 10 min |
| Default forecast samples (Phase 3) | 10 | 20 | 50 |

The user can override the profile. A change applies at the next lease, and DuckDB settings change only between queries. The pressure state always overrides the profile.

## Leases
`async with rm.lease(ResourceEstimate(memory_mb, kind, priority)) as lease:` exposes `batch_rows`, `should_yield()` and `shrink_events`. A lease is granted when `used + estimate <= budget` and pressure allows it. An estimate above the whole budget fails fast with a plain explanation. Reduced batches or holds are recorded in the task `notes` and shown in the UI.

## Background tasks
asyncio scheduler with priorities interactive > background > maintenance, a bounded thread pool for blocking work, and a cooperative `CancelToken` checked at page boundaries. States: `queued`, `waiting_resources`, `running`, `paused`, `completed`, `failed`, `cancelled`, `interrupted`. Tasks persist in SQLite, and running tasks become `interrupted` after a restart. Progress events are limited to 4 per second per task. Phase 1 types: `sync_bars`, `import_file`, `export_bars`, `refresh_symbol_universe`, `validate_dataset`.
