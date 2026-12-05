# Quantora

A private, local-first macOS research terminal for Apple Silicon. It stores market data on the machine, charts it, and adapts its work to available memory. It is for research, education and simulation only: no trading, no telemetry, no cloud backend. It must run well on a 16 GB Mac.

The desktop app is a Tauri 2 shell (Rust) around a React UI. The shell starts a Python 3.12 engine and talks to it on `127.0.0.1`. Market data lives in DuckDB; app state lives in SQLite. The engine is the only path to the network, and offline is the default on first launch.

## Status

Phase 1 through the screens (milestones M0–M6) is done: the engine, the shell, and the Onboarding, Dashboard, Asset, Watchlists, Data, System and Settings screens. See [docs/PROGRESS.md](docs/PROGRESS.md).

| Phase | What it builds |
|---|---|
| 1 (current) | App foundation, data, charts and hardware-aware resource management. Only M7 verification is left. |
| 2 | Analysis engines: indicators, volume, statistics, multi-timeframe, patterns, market regime, scanner. |
| 3 — Kronos | Official Kronos-base in its own model-worker process. It runs on the CPU first as a reference, then on the Apple GPU (MPS). This phase also adds the scheduler that loads and unloads models, the Forecast Lab screen, statistical baselines, and one alternative model. |
| 4 — LLM | OpenAI integration: routing between cheaper and stronger models, the Research Manager and its agents, a validator, reports, and a Cost Manager for API spend. |
| 5–8 | Fundamentals and sentiment, advanced intelligence, model evaluation, then hardening, packaging and backup. |

## Requirements

- macOS on Apple Silicon
- [uv](https://docs.astral.sh/uv/) and Python 3.12 (`>=3.12,<3.13`)
- Node `>=22.12.0 <23` and pnpm 10.20.0
- Rust via rustup (`/opt/homebrew/opt/rustup/bin` or `~/.cargo/bin`)

## Setup

From the repo root:

```bash
make setup
```

That runs `uv sync --frozen` in `engine/` and `pnpm install --frozen-lockfile` in `app/`. Both lockfiles are the install path.

## Run

```bash
make dev        # Tauri app; data goes to .dev-data-tauri/
make dev-web    # browser harness at http://localhost:1420; Ctrl-C stops the engine and Vite
make seed-dev   # Binance public data plus a DEMO dataset into .dev-data/ (stop dev-web first)
make app-debug  # debug .app, signed with an Apple Development certificate when one is valid
```

Dev targets set `QUANTORA_DATA_DIR` to a folder inside the repo. The installed default is `~/Library/Application Support/Quantora/`. Do not point development or tests at that folder.

## Checks

```bash
make lint   # ruff, mypy, eslint, tsc, clippy, and a check that generated API types are current
make test   # engine pytest (live tests excluded), app vitest, shell cargo test
make e2e    # Playwright smoke; stop make dev-web first
```

GitHub Actions runs that same `make test` on macOS for pushes to `main` and for pull requests (`.github/workflows/test.yml`). Live tests and `make e2e` stay local.

Live provider tests are opt-in: from `engine/`, `uv run pytest -m live -q`. The Alpaca live check is run by hand and prompts for the key; do not put that key in the repo, the environment, or a commit.

Regenerate the TypeScript client after an API change with `make typegen`, then commit `app/src/engine/openapi.json` and `app/src/engine/schema.d.ts`.

## Layout

| Path | What it is |
|---|---|
| `engine/` | Python engine (`quantora_engine`), tests, memory benchmark |
| `app/` | React UI and the Tauri shell (`src-tauri/`) |
| `docs/` | Spec, design, architecture, data semantics, progress |
| `Makefile` | Setup, lint, test, dev, typegen |

## Docs

- [Product spec](docs/PRODUCT_SPEC.md)
- [Phase 1 design](docs/superpowers/specs/2026-12-02-quantora-phase1-design.md) — binding for Phase 1
- [Architecture](docs/ARCHITECTURE.md)
- [Data](docs/DATA.md)
- [Security](docs/SECURITY.md)
- [Known limitations](docs/KNOWN_LIMITATIONS.md)
- [Progress](docs/PROGRESS.md)
