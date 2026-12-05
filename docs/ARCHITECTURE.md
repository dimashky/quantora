# Architecture

Source of truth: [Phase 1 design](superpowers/specs/2026-12-02-quantora-phase1-design.md) §1. This page is the short form.

Quantora is a local-first macOS research app for Apple Silicon. It does research, education and simulation only, with no trading and no telemetry.

```
Tauri 2 shell (Rust) ── stdin JSON lines ──▶ Engine (Python 3.12, FastAPI/uvicorn on 127.0.0.1)
        ▲                 ◀── stdout READY port=N          api · hardware · resources · tasks · net · data
        └── {port, token} ──▶ React UI (WebKit) ⇄ engine over HTTP (JSON + Arrow IPC) and WS /events
```

## Principles
- **Disk is the source of truth.** DuckDB has a profile-set `memory_limit` and a spill directory.
- **Streaming.** Sync and import merge one page at a time and release it.
- **Capped chart window.** Older bars load lazily as the user scrolls.
- **Leases.** Every heavy job runs under a ResourceManager lease, throttled or held by the pressure state machine.
- **One internet path.** `net/EgressGateway` is the only route out, and offline is the default on first launch.
- **No resident model in Phase 1.** From Phase 3, each model runs in its own worker process.

## Modules
| Module | Responsibility | Phase |
|---|---|---|
| `app/src-tauri` | Window, single instance, engine lifecycle, Keychain | 1 |
| `app/src` | UI screens, engine client, chart worker | 1+ |
| `engine/api` | HTTP routes, WS events, auth, Host/Origin checks | 1 |
| `engine/hardware` | Static hardware facts and live metrics | 1 |
| `engine/resources` | Profiles, pressure state, leases | 1 |
| `engine/tasks` | Background queue, persistence, cancel/pause | 1 |
| `engine/net` | Egress gateway, network modes, rate limiters, retries | 1 |
| `engine/data` | Instruments, bars, coverage, quality, calendars, sync, import/export | 1 |
| `engine/analysis` | Indicators, volume, statistics | 2 |
| `engine/models` | ForecastModel adapters, model workers, ModelScheduler | 3 |
| `engine/orchestrator` | Research Manager, agents, OpenAI client, cost manager | 4 |

## Repo layout
`app/` (pnpm, Vite, React 19, TS strict; `src-tauri/`), `engine/` (uv, `quantora_engine/`, `tests/`, `bench/`), `docs/`, `Makefile` (`setup`, `test`, `lint`, `typegen`, `bench`).

User data lives in `~/Library/Application Support/Quantora/`: `market.duckdb`, `app.sqlite`, `tmp/`, `logs/`, `cache/`.

## Related documents
[SECURITY](SECURITY.md) · [DATA](DATA.md) · [RESOURCE_MANAGEMENT](RESOURCE_MANAGEMENT.md) · [MODEL_LIFECYCLE](MODEL_LIFECYCLE.md) · [DEPENDENCIES](DEPENDENCIES.md) · [HARDWARE](HARDWARE.md) · [KNOWN_LIMITATIONS](KNOWN_LIMITATIONS.md) · [ADRs](adr/)
