# Phase 4 review (4A to 4F)

Written from the code on `feat/phase4f-close`. Status: **done**, **partly**, **deferred**.

| Deliverable | Status | Evidence |
| --- | --- | --- |
| Gateway-only LLM calls, Hybrid only, audited | done | `net/gateway.py`, `net/llm_transport.py`, `tests/net/test_gateway_llm.py`, `tests/llm/` |
| Keychain key, never logged | done | `core/secrets.py`, `app/src-tauri/src/secrets.rs`, Rust tests |
| Hard cost caps, ledger, cache | done | `cost/`, `tests/cost/` |
| Fixed tool registry with compact evidence | done | `research/tools.py`, `summaries.py`, `tests/research/test_tools.py` |
| Plan, analysts, validator, report, history | done | `research/*.py`, `tests/research/test_task.py` |
| Offline / budget-spent local report | done | `test_offline_run_gives_a_local_report`, `test_budget_spent_falls_back_to_the_local_report` |
| Research screen, AI settings, usage panel | done | `app/src/screens/Research`, `Settings/AiSection.tsx`, `SystemMonitor/UsagePanel.tsx` |
| Economy: one resident model, peak in budget | partly | `engine/bench/results/phase4f/workload_economy.json` ran baselines only; a run with real weights and a 16 GB machine are owner checks |
| ChatGPT sign-in | partly | built and tested with scripted replies (`llm/chatgpt_auth.py`, `tests/llm/test_chatgpt.py`, Rust secret-line tests, `ChatGptPanel`); not run against the real service, so model ids and plan-limit errors are unverified |
| Spike S3 (model ids, prices) | deferred | needs the owner's key: `tests/live/openai_live_check.py` |
| Fundamentals, news | deferred | marked "Not available" in every report |
| Socket guard over a full run; resume with no second charge | deferred | rulings R13 |
| Research screen checked in the running app | deferred | covered by Vitest only; owner check |
| Model `claim_check` call | deferred | ruling R12: deterministic checks instead |
