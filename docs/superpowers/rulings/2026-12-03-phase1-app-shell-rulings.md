# Phase 1 app shell (Plan B1) — rulings made during execution

This document lists every decision made on the owner's behalf while executing [the B1 plan](../plans/2026-12-03-phase1-app-shell.md), in the order the decisions were made.
- The decisions are copied from the execution ledger. The ledger is deleted after the final review.
- Each ruling states what it costs if it turns out to be wrong.
- Rework any ruling you disagree with.

The design gate (M5b) was approved by the owner on 2026-12-04.

## Pre-flight (plan conflicts resolved before Task 1)

- **R1.**
  - **Decision:** `make dev` exports `QUANTORA_DATA_DIR=<repo>/.dev-data-tauri` (gitignored), and the engine inherits it. Task 8 greps that folder, and Task 16 launches the debug binary with the same variable. Release builds use the default path.
  - **Why:** CLAUDE.md forbids touching the real data folder.
  - **Cost if wrong:** one Makefile line.
- **R2.**
  - **Decision:** Task 7 adds a `crash_after:<seconds>` mode to `fake_engine.py`.
  - **Why:** the restart test needs it.
  - **Cost if wrong:** trivial.
- **R3.**
  - **Decision:** Task 11 builds its Arrow fixture inside the test with apache-arrow `tableToIPC`, matching the engine's `/bars` schema.
  - **Why:** this avoids sharing fixtures across languages.
  - **Cost if wrong:** trivial.

## During execution

- **R4.**
  - **Decision:** `GET /tasks` clamps an out-of-range `limit` to 1–500 instead of returning 422.
  - **Why:** this matches `/issues`.
  - **Cost if wrong:** a trivial change.
- **R5.**
  - **Decision:** `last_error_code` and `last_error_at` are recorded through a new market migration (`002_coverage_error_detail.sql`), which stores the real failure time.
  - **Why:** the spec asks for a failure time.
  - **Cost if wrong:** one migration.
- **R6.**
  - **Decision:** `POST /providers/{id}/test` returns 409 `provider.missing_credentials` when no key is set. The global `ProviderError` 502 is unchanged.
  - **Why:** a missing key is a local configuration problem, not a provider failure.
  - **Cost if wrong:** trivial.
- **R7.**
  - **Decision:** the Task 4 blank-window check was carried to a manual check, then confirmed by eye: the window shows the Night background. That check also confirmed that the app quits cleanly ("engine stopped (code 0)").
  - **Why:** screen capture of the unbundled dev binary was not possible.
  - **Cost if wrong:** none, because it was confirmed.
- **R8.**
  - **Decision:** the manual devtools check in Task 8 was replaced by two `#[ignore]` tests:
    - a real-Keychain round trip under the separate service `com.quantora.app.test`, using dummy values that are deleted afterwards;
    - a real-engine `secret.update` test whose logs are then grepped for the value.
  - **Why:** the devtools check can't be driven automatically, and the real app's Keychain item must never be touched.
  - **Cost if wrong:** the owner repeats the devtools check by hand.
- **R9.**
  - **Decision:** the restart banner shows "attempt n of 5" as attempt + 1, so there are 5 tries in total.
  - **Cost if wrong:** trivial.
- **R10.**
  - **Decision:** the migration-failure hint now carries the backup path. This was fixed on the engine side (`store/migrate.py`) during Task 12's fix round.
  - **Why:** the spec requires it.
  - **Cost if wrong:** trivial.
- **R11.**
  - **Decision:** the dev seed's equity import fixture lands on a fictitious `demo:DEMO` instrument. It is written by the dev-only `app/scripts/seed_equity_instrument.py`, and only into `<repo>/.dev-data`, behind a strict resolved-path guard.
  - **Why:** the API adds instruments only from a provider's symbol list, and the harness has no Alpaca key.
  - **Cost if wrong:** dev-only data; delete `.dev-data` and re-seed.
- **R12.**
  - **Decision:** the missing WebSocket library was fixed as an inserted Task 14a: a pinned `websockets` package, plus an integration test that opens `/events` on a real uvicorn server.
  - **Why:** the System monitor and Review Focus 4 depend on live events, and `/events` had never worked against a real engine.
  - **Cost if wrong:** one extra small commit.
- **R13.**
  - **Decision:** the navigation policy for the Lightweight Charts attribution link is deferred to Plan B2. B2 will refuse remote navigation and new windows, or open them externally after a confirmation.
  - **Why:** WKWebView drops a `_blank` link with no handler, and no fetch happens.
  - **Cost if wrong:** a click could open the remote site.
- **R14.**
  - **Decision:** `websockets==17.4` stays exact-pinned in `pyproject.toml`.
  - **Why:** uvicorn's `ws="websockets-sansio"` depends on the sans-I/O API. The pin is documented in `DEPENDENCIES.md`.
  - **Cost if wrong:** inconsistent pinning style only.
- **R15.**
  - **Decision:** the System monitor got a polish pass before the gate:
    - last-value labels are off;
    - the compressed-memory line is dashed;
    - the App n/a reason is accurate in both contexts;
    - status-poll subscriptions are split per section.
  - **Why:** the gate screenshots must not look broken.
  - **Cost if wrong:** one small commit.
- **R16.**
  - **Decision:** critical memory pressure keeps the Fall colour, consistent with the status bar. The owner was asked at the gate and left it unchanged.
  - **Cost if wrong:** a colour swap.
- **R17.**
  - **Decision:** two doc wording fixes after the Task 16 review (first-launch timing miss, chart timing method) were made by the controller without a re-review.
  - **Cost if wrong:** wording only.

- **R18.**
  - **Decision:** the startup race (final review I2) uses the smaller fix: the initial `engine_state` reply is ignored once any `engine://state` event has been applied. No sequence number was added to the Rust state.
  - **Why:** it closes the race with no change to the shell.
  - **Cost if wrong:** add a `seq` field later.
- **R19.**
  - **Decision:** the final review's remaining minors (M1, M3, M4, M7, M8, M9) and its "B2 must carry" list were folded into Plan B2, mostly as Task 2a. Metric readouts are not marked "Last known" while the event stream is down; that is cosmetic and also goes to B2.
  - **Why:** none of them blocks merging B1.
  - **Cost if wrong:** they surface during B2 instead.

## Final review

The final whole-branch review (opus) found 0 Critical, 2 Important (I1, I2) and 9 Minor. One fix wave (bae74b5..8e660c4) fixed I1, I2, M5 and M6, and a scoped re-review approved it.

## Carried to Plan B2

- A navigation policy for remote links (R13).
- Settings saves invalidate the `settings` and `systemStatus` queries.
- After a failed key replace, the UI re-queries the key status.
- Lazy scroll-back loading, the 20k-bar cap, the display time zone and hover prefetch on the Asset workspace.
- A confirm step before cancelling a task.
- Pressure thresholds served by `/system/status` instead of copied into the UI.
- A live egress log.
- Helpers shared between screens moved out of `AssetWorkspace/`.
- A theme and colour-blind switch in Settings.
- Metric readouts marked "Last known" while the event stream is down (R19).
- A seeded equity 1h dataset and a seeded gap, so e2e covers `bars.rth_only` and the amber bands.
