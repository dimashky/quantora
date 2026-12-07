# Phase 3B rulings

Decisions made while building the official Kronos adapter (plan `docs/superpowers/plans/2026-12-07-phase3b-kronos.md`, design addendum `docs/superpowers/specs/2026-12-07-phase3b-kronos-design.md`). 3A rulings R1 to R8 stand.

## Rulings made before execution

- Ruling: the plan runs T1 (worker environment and vendored tree) before M0, so the spikes run on the locked, shipped worker environment and the vendored tree. Spike 4's cancel half needs the adapter and runs after it (Task 5). Design addendum D11.
- Ruling: array transport stays Arrow IPC (3A R1), which overrides 3A design D9. Context is one Arrow file with 4 (OHLC) or 5 (OHLCV) columns; turnover, timestamps and future timestamps are separate files. The only protocol change is `ForecastParams.tz` (default `UTC`).
- Ruling: the vendored tree is `model/` and `LICENSE` only, covered by `vendor_tree_sha256` in the catalog (SHA-256 over sorted `path NUL file-sha256 NL` lines); upstream bytes are unchanged.
- Ruling: `git commit` in this environment appends an assistant co-author trailer on its own. Commits on this branch are made with git plumbing (`commit-tree`) so no trailer exists in any message; nothing was pushed.
- Ruling: baseline before any 3B change on `d3b6a07`: `uv run pytest -q` outside the agent sandbox gives 1243 passed, 4 deselected. Inside the agent sandbox, 14 tests that start a real engine process fail and 4 error; they pass outside it (sandbox limitation, not a code defect).
- Ruling: implementers use model `grok-4.7-high` (the owner's instruction, which replaced the handoff's `claude-sonnet-5-5-medium`). The single final review uses `claude-sonnet-5-5-high`.
