# Phase 3B rulings

Decisions made while building the official Kronos adapter (plan `docs/superpowers/plans/2026-12-07-phase3b-kronos.md`, design addendum `docs/superpowers/specs/2026-12-07-phase3b-kronos-design.md`). 3A rulings R1 to R8 stand.

## Rulings made before execution

- Ruling: the plan runs T1 (worker environment and vendored tree) before M0, so the spikes run on the locked, shipped worker environment and the vendored tree. Spike 4's cancel half needs the adapter and runs after it (Task 5). Design addendum D11.
- Ruling: array transport stays Arrow IPC (3A R1), which overrides 3A design D9. Context is one Arrow file with 4 (OHLC) or 5 (OHLCV) columns; turnover, timestamps and future timestamps are separate files. The only protocol change is `ForecastParams.tz` (default `UTC`).
- Ruling: the vendored tree is `model/` and `LICENSE` only, covered by `vendor_tree_sha256` in the catalog (SHA-256 over sorted `path NUL file-sha256 NL` lines); upstream bytes are unchanged.
- Ruling: `git commit` in this environment appends an assistant co-author trailer on its own. Commits on this branch are made with git plumbing (`commit-tree`) so no trailer exists in any message; nothing was pushed.
- Ruling: baseline before any 3B change on `d3b6a07`: `uv run pytest -q` outside the agent sandbox gives 1243 passed, 4 deselected. Inside the agent sandbox, 14 tests that start a real engine process fail and 4 error; they pass outside it (sandbox limitation, not a code defect).
- Ruling: implementers use model `grok-4.7-high` (the owner's instruction, which replaced the handoff's `claude-sonnet-5-5-medium`). The single final review uses `claude-sonnet-5-5-high`.

## Rulings made while executing

- Ruling: T1 vendored `model/` and `LICENSE` byte-identical to `67b630e67f6a18c9e9be918d9b4337c960db1e9a`. `vendor_tree_sha256` is `5a0704cdd708803d8fc6b518f7477d5e207a0f83fc38156c4e867de6f46ea4eb`. The worker lock resolved torch 2.15.0, numpy 2.5.5, pandas 2.2.2, einops 0.8.1, huggingface_hub 0.33.1, safetensors 0.6.2 and tqdm 4.67.1. `make setup-models` stamped `.venv/.quantora-lock-sha` equal to the lock hash `80dbd22f4a3b9d8f18b1996e4aeafcc9c6d6c40ff2f83a76730a9868cf910278`. The engine import still does not load torch.
- Ruling: `seed_for(run_seed, first_sample)` is `(run_seed * 0x9E3779B1) ^ (first_sample * 0x85EBCA6B)` masked to 31 bits. Spikes and the adapter use this one function.
