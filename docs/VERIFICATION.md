# Phase 1 verification (M7)

One section per check in design §12 (`docs/superpowers/specs/2026-12-02-quantora-phase1-design.md`). Each records the command, the date, the commit and what was seen. Machine: the owner's Apple Silicon Mac (see `docs/HARDWARE.md`). Branch `feat/phase1-m7`.

## Check 1: lint and tests

- **Command:** `make lint test e2e`
- **Date and commit:** 2026-12-05, `2b1d5df`.
- **Result:** passed, with no warnings.
  - Lint: ruff, ruff format, `mypy --strict`, tsc, eslint, prettier, clippy; generated types fresh.
  - Engine pytest: 598 passed, 4 live tests deselected.
  - App vitest: 448 passed.
  - cargo test: 32 passed, 3 ignored.
  - Playwright e2e: 30 passed, plus 2 screenshot specs.

## Check 2: end to end

Pending: an owner-run check (Task 10).

## Check 3: offline

Pending: an owner-run check (Task 10).

## Check 4: memory

Pending (Task 9).

## Check 5: pressure

Pending (Task 9).

## Check 6: approximating 16 GB

Pending (Task 9).

## Check 7: data integrity

Each item is pinned by tests that run in `make test` (check 1).

| Item | Tests |
|---|---|
| Quality fixtures are flagged correctly | `engine/tests/data/test_quality.py::test_fixture_flags`, plus the per-rule tests in that file |
| The unfinished candle is never stored | `engine/tests/providers/test_binance.py::test_final_cutoff`, `engine/tests/providers/test_alpaca.py::test_15min_delay` |
| A revised bar is updated and logged | `engine/tests/data/test_bars.py::test_revision_detected`, `engine/tests/data/test_sync.py::test_revision_logged`, `engine/tests/data/test_quality.py::test_revision_issues` |
| Re-syncing the same range creates no duplicates | `engine/tests/data/test_bars.py::test_merge_idempotent`, `::test_large_page_idempotent`, `engine/tests/data/test_sync.py::test_interrupt_resume_equals_uninterrupted` (count = distinct count) |
| Importing over a synced range leaves the provider dataset unchanged, and both can be selected | `engine/tests/data/test_import_export.py::test_import_isolated_from_provider`, `::test_reimport_is_idempotent` |
| Derived 1h volume equals the sum of its 30m bars | `engine/tests/data/test_derive.py::test_derive_1h_volume_sum` |
| Split adjustment scales prices and volume | `engine/tests/data/test_adjust.py::test_aapl_split_2020`, `::test_reverse_split`, `::test_two_splits_compound`, `::test_raw_is_untouched_by_splits`, `engine/tests/api/test_bars_api.py::test_adjust_split_over_the_api` |

Newest-first sync adds two more: the bars either side of a window edge are validated together (`test_sync.py::test_bars_either_side_of_a_window_edge_are_checked_together`), and a resumed walk ends with every bar (`::test_interrupted_backfill_resumes_in_its_window`).

## Check 8: persistence and recovery

### 8.1 Quit and relaunch

Pending: this needs the app on a tmp data folder. The app is single-instance, and the owner's copy was running on `.dev-data-tauri`. It is run with the owner's checks (Task 10).

### 8.2 Engine killed mid-sync (2026-12-05, `2b1d5df`)

- **How:** a standalone engine (`engine/.venv/bin/python -m quantora_engine`, started as the shell starts it: stdin `init`, then `READY port=N`) on a tmp data folder, in Sync mode, with no key. It synced BTCUSDT 1m from Binance, 20 days back.
- **Before the kill:** the task was running with 5,999 bars stored, newest first, from 2026-12-05 17:38 back to 2026-12-01 13:40.
- **`kill -9`:** the engine exited at once (signal 9).
- **Restart on the same folder:** the task was `interrupted`.
- **Resume** (`POST /tasks/{id}/resume`): completed with 28,799 bars from 2026-11-15 17:40 to 2026-12-05 17:38. That is 28,799 minutes, so **0 bars missing**. The engine then shut down cleanly on `shutdown` (exit 0).
- **The app's side** (the supervisor restarts the engine and shows the banner) is pinned by `app/src-tauri/tests/engine_supervisor.rs` (crash restart and backoff) and the shell's engine-down banner tests. The eye check in the app runs with Task 10.

### 8.3 Injected migration failure (2026-12-05, `2b1d5df`)

- **How:** a throwaway copy of the engine package with an extra app migration, `004_m7_fail.sql` (`CREATE TABLE half_done …; THIS IS NOT SQL;`), started on a scratch copy of `.dev-data`. The repository's migrations were not touched.
- **Result:** the engine exited 1, and printed this on stderr:

  ```json
  {"code": "store.migration_failed", "message": "Updating the database to version 4 failed: near \"THIS\": syntax error", "hint": "Your data was left unchanged. A backup was saved at …/app.sqlite.pre-v4.bak."}
  ```

- **The database was untouched:** `app.sqlite` had the same SHA-1 before and after, and `half_done` does not exist.
- **The backup exists:** `app.sqlite.pre-v4.bak`.
- **The error screen:** `app/src/shell/shell.test.tsx` ("store.migration_failed also shows the backup path from the hint") and `engine_supervisor.rs` (a migration failure is final at once, with no restart loop). The eye check in the app runs with Task 10.

## Check 9: UI smoothness

Pending: an owner-run check (Task 10).

## Check 10: security (2026-12-05, `2b1d5df`)

Run against the owner's debug build, with its engine on `.dev-data-tauri` (pid 81117, port 50287).

- **No secrets in the data folders or logs.** Run over `.dev-data-tauri`, `.dev-data` and `.dev-data-onboarding`, listing matching files only and never printing a match:

  ```bash
  grep -rlaE '\b(PK|AK)[A-Z0-9]{16,}\b' <data>
  grep -rlaE '\b[A-Za-z0-9/+]{40}\b' <data>
  ```

  - The key-ID shape (`PK`/`AK`…) matched nothing.
  - The 40-character shape matched only inside the DuckDB market files (`market.duckdb`, its WAL and backup). These are compressed bar pages.
    - `.dev-data`, which never held a key, has 89 such runs.
    - `.dev-data-tauri` has 7. Without printing them: they are all letters with almost no digits, in binary context, so they are not secret-shaped.
  - `app.sqlite` and `logs/` matched nothing.
  - The owner may run their own exact search in their terminal; the agent never sees the key.
- **`ps -Eww` on the engine:**
  - argv is `python -m quantora_engine`.
  - No Alpaca name or value is in the environment. The only token-named variable was the launching terminal's own `CLAUDE_CODE_MESSAGING_TOKEN`, inherited because the app was opened from that shell; it is not a Quantora secret.
- **Token and Host checks:**

  | Request | Status |
  |---|---|
  | No token | `401` |
  | Wrong token | `401` |
  | Wrong `Host` (`evil.example`) | `403` |

  The plan expected 400 or 421 for the wrong Host. The engine refuses it with 403, which is still a refusal.
- **CSP:** `app/src-tauri/tauri.conf.json` sets `default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*`, so no remote origin is allowed. Two parts are left for Task 10:
  - The Web Inspector check (`fetch("https://example.com")` refused) is an owner step.
  - The OS-level offline check (`nettop`, `lsof`) belongs with check 3. In Sync mode, `lsof` showed the engine's loopback listener and one HTTPS connection to Binance, as expected.
