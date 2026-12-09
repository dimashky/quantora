# Phase 4 — OpenAI and Controlled Research Orchestration (umbrella plan)

## Context

Phases 1–3 are on local main (3F pending merge). Quantora can store data, compute indicators, volume statistics, structure, patterns, regimes and relationships, run Kronos, Chronos-Bolt and baseline forecasts, and score walks. It cannot answer a research question in plain language. Phase 4 (`docs/PRODUCT_SPEC.md` §5.5, §6, §9, §10, §13, §15, Phase 4 list) adds that: an OpenAI reasoning layer that plans a fixed research workflow, runs local analytical tools, validates the evidence, and writes a cited report, all within network, memory and spending limits.

**Locked by the owner (this session):**
- **L1.** Model calls use **LangChain** (`langchain-openai` `ChatOpenAI`). Orchestration is Quantora's own small, fixed state machine. LangGraph and the OpenAI Agents SDK are not adopted.
- **L2.** Two auth backends. An **OpenAI API key** is the default. **ChatGPT sign-in** (the Codex OAuth flow LangChain exposes as `openai_codex`) is a second, opt-in backend, built only if spike S2 passes. §5.5 of the spec is amended to say so (task 4F-T3).
- **L3.** One umbrella plan with sub-phases 4A–4F, one branch each. At the start of each sub-phase, copy its section into `docs/superpowers/plans/2026-12-09-phase4X-<name>.md` and expand each task into TDD steps. Write each sub-phase's rulings to `docs/superpowers/rulings/`.

Execute the sub-phases in this order: 4A → (4B ∥ 4E) → 4C → 4D → 4F. 4E depends on 4A only.

## Global Constraints (binding for every sub-phase)

- **Inherited.** All of `CLAUDE.md`, the Phase 1 design, and the Phase 3 honesty rules. `make lint` and `make test` stay pristine. Conventional commits with no assistant attribution. New migrations only; the highest applied app migration is `006_forecasts.sql`. Never touch the real data folder; tests use a tmp `QUANTORA_DATA_DIR`.
- **One path out.** Every LLM byte goes through `EgressGateway`. LangChain receives an `httpx.AsyncClient` built only in `net/`, with `trust_env=False`, no redirects, and a transport that calls `gateway.request()`. The SDK's own retries are off (`max_retries=0`); the gateway owns retries and Retry-After. `tests/test_no_raw_http.py` stays green, and `langchain*` and `openai` imports are allowed only in `quantora_engine/llm/`.
- **No side channels.** LangSmith tracing is forced off before any LangChain import (`LANGSMITH_TRACING=false`, `LANGCHAIN_TRACING_V2=false`, set in `llm/__init__.py`). A socket guard test runs a full research workflow and fails on any `socket.connect` that does not go through the mock transport. The SDK never reads `OPENAI_API_KEY` from the environment: a canary value in the env must never appear in a request.
- **Network modes.** Offline sends nothing. Sync allows data providers only and **refuses LLM hosts** (§13.2). Hybrid allows providers plus `LLM_HOSTS`. LLM hosts are keyword-only on the gateway, like `model_hosts` (Phase 3 R5). Refusals are audited `egress_blocked`. Audit detail for an LLM call is `{backend, model, tier, input_tokens, output_tokens, cost_usd_micros, research_id}`: no prompt text, no headers, no query values.
- **Secrets.** New `SecretStore` names are `openai.api_key`, `chatgpt.access_token`, `chatgpt.refresh_token` and `chatgpt.account_id`. They live in the Keychain and are passed over stdin, like the Alpaca key. Never ask for, read or handle the owner's OpenAI key or ChatGPT tokens. Live checks are scripts the owner runs, prompting with getpass (the `tests/live/alpaca_live_check.py` pattern).
- **Data minimisation (§13.3).** Only compact tool summaries go to the LLM, never raw bar arrays. Each payload is capped (`llm.max_input_chars`, default 60 000) and refused, not truncated, above the cap. Requests are sent with `store: false`. File paths, watchlist names, other instruments and settings never go out. The user can preview the outbound payload before a run.
- **Money.** No call is sent without a Cost Manager reservation. Budgets are hard caps: a call that would exceed one is refused with `cost.budget_exceeded`, never sent "just this once". On the ChatGPT backend there are no dollars; caps are on tokens and requests.
- **Honesty.** Every report claim carries `evidence_ids` that exist in the run's evidence table. Facts (observed and calculated evidence) are kept apart from interpretation. Forecasts stay "uncalibrated" unless an evaluation says otherwise. No claim may use buy, sell, target, signal, recommend, guarantee, "will" or "going to". Skipped, reduced or substituted analysis is listed in the report (§10). No investment advice.
- **Simple and controlled.** A fixed pipeline. At most one follow-up analysis round per run (`research.max_rounds = 2`). At most 6 LLM calls per run (`research.max_llm_calls`). The LLM never runs arbitrary code, SQL or file access. Tools are a fixed, schema-validated registry.
- **Resources.** The LLM path is lazy-imported, so the engine does not load LangChain until research is used. Analytical steps run under `ResourceManager` leases. Forecasts go through the existing `ModelManager` and task queue and are never loaded directly (§6.4). Economy runs forecasts one at a time with unload between models. Shutdown stays within 4 s: in-flight LLM calls are cancelled through `gateway.cancel_all`.
- **Tests.** All tests run with no network. LLM responses are scripted through respx on the gateway transport (`tests/llm/fakes.py`). A new `live_llm` marker is excluded by default in both `addopts` and the Makefile.

## Shared design (decided here, used by several sub-phases)

- **D1. Package layout.** New code lives in `engine/quantora_engine/`:
  - `llm/`: `client.py` (the `ChatOpenAI` factory per backend), `routing.py`, `schemas.py` (pydantic I/O models), `backends.py` (API key and ChatGPT);
  - `cost/`: `manager.py`, `prices.py`, `ledger.py`;
  - `research/`: `tools.py`, `summaries.py`, `plan.py`, `analysts.py`, `validator.py`, `report.py`, `task.py`, `store.py`;
  - `net/llm_transport.py`: the gateway-backed httpx transport, the only new httpx user.
- **D2. Tiers, not model names.** `routing.route(purpose)` maps a purpose to a tier:
  - `intent` and `claim_check` → `light`;
  - `synthesis` → `reasoning`.

  The settings `llm.models.{backend}.{tier}` hold the model ids. Defaults are recorded from spike S3 (the live model list), not guessed. Unknown ids fail closed with `llm.model_unknown`.
- **D3. Prices.** `cost/prices.py` reads a user-editable price table in settings (USD per 1M input, cached-input and output tokens, per model) that carries an `as_of` date. Its seed values come from spike S3. A model with no price is refused on the API-key backend (`cost.price_missing`). Cost is computed in integer micro-dollars.
- **D4. Cost flow.**
  - `estimate(messages, max_output_tokens)` uses local chars/3.5 × 1.15 for input plus `max_output_tokens`, priced at the uncached rate.
  - `reserve()` checks the per-call, per-run, per-day and per-month caps, then holds the amount.
  - After the call, `settle(usage_metadata)` records the actual cost and releases the difference.
  - The ledger (`llm_calls`) is the single source for spend. Months follow the display time zone.
  - Default caps: $20.00 per month, $0.50 per run, $0.10 per call. On the ChatGPT backend: 200 requests and 2M tokens per day.
- **D5. Cache.** Key: `sha256(backend, model, tier, canonical_payload, schema_version)`. A hit returns the stored structured output with cost 0 and is marked `cached` in the ledger. TTL is 24 h, or until any cited dataset's coverage end moves.
- **D6. Evidence model.** Every tool result becomes rows in `research_evidence`:
  - fields: `{id, kind (observed|calculated|statistical_estimate|model_forecast), tool, params_hash, dataset (instrument, tf, source), as_of_ms, summary_json, quality_flags}`;
  - ids are short and stable within a run (`E12`). Reports cite those ids. The UI links each id back to its data.
- **D7. Workflow (§9 mapped).**
  1. **Intent** (LLM light, structured `ResearchPlan`).
  2. **Resource plan** (deterministic).
  3. **Data check**: coverage and quality, plus an optional sync only in sync or hybrid mode, and only with user confirmation.
  4. **Technical and Volume Analysts** (deterministic tools).
  5. **Forecasting Analyst** (sequential model runs through tasks).
  6. **Validator** (deterministic rules, plus an LLM light claim check after the report).
  7. **Report** (LLM reasoning, structured `Report`).
  8. **Store**.

  Step 10, outcome evaluation, reuses the Phase 3 forecast outcome join.
- **D8. Offline research.** With no LLM available (offline or sync mode, no credentials, or budget spent), the same pipeline runs with a deterministic intent parser for the supported question templates and a template report built from the findings. It is labelled "Local report: no AI interpretation". This keeps §13.1 true and gives a no-cost fallback.
- **D9. Parallelism (§6 last lines).**
  - Analyst tool calls in one step run with `asyncio.gather`, limited to `profile.bg_concurrency` and each under a lease.
  - Pressure `elevated` → concurrency 1. `critical` → checkpoint and hold.
  - Forecast models always run one at a time (`model_slots`). Each model is unloaded after use when `model_idle_unload_s == 0` (Economy). That keeps "complete research without loading every model at once" true by construction.

---

## 4A — LLM platform, gateway, secrets and Cost Manager (branch `feat/phase4a-llm-platform`)

**Goal:** a budget-enforced, audited, gateway-only `ChatOpenAI` call on the API-key backend, plus usage visibility. No research yet.

**4A-S1. Spike: LangChain footprint and transport.** Script `engine/bench/phase4a/spike1_langchain.py`.
- Pin `langchain-openai` and `langchain-core` (and their transitive `openai`) in `engine/uv.lock`.
- Measure the `phys_footprint` delta of importing them. **Gate:** ≤ 120 MB on Economy.
- Prove, against respx, that `ChatOpenAI(api_key=..., http_async_client=<gateway client>, max_retries=0, use_responses_api=True)` sends every request through the transport, and that `bind_tools`, `with_structured_output(..., method="json_schema", strict=True)`, `usage_metadata` and `store=False` behave as documented. Confirm the exact parameter names against current docs (Context7) and record them.
- **Fail path:** if the gate or the transport proof fails, record the ruling and implement `llm/client.py` as a thin Responses API client (`POST /v1/responses`, function tools, `text.format` json_schema, `usage.input_tokens/output_tokens/input_tokens_details.cached_tokens/output_tokens_details.reasoning_tokens`) behind the same interface. Nothing above `llm/` changes.

**4A-S3. Spike: model ids and prices.** This is an owner-run script (`tests/live/openai_live_check.py`, getpass). It lists the models available to the key and makes one tiny call per tier, writing `tests/live/openai_live_results.json` (ids, usage, no key). The rulings record the tier defaults and the price table with its `as_of` date, taken from OpenAI's pricing page by the owner. Until then, tier ids are unset and the UI shows "Choose a model".

**Tasks**
- **T1. Gateway LLM hosts.**
  - `net/gateway.py`: add `LLM_HOSTS = {"api.openai.com"}`, a keyword-only `llm_hosts`, and `NetworkMode.HYBRID` semantics (provider and LLM hosts). Sync refuses LLM hosts with `network.llm_needs_hybrid` (hint: "Switch to Hybrid in Settings").
  - Update the `HYBRID` comment.
  - Tests in `tests/net/test_gateway_llm.py`: every mode × host class; a redirect is refused; a refusal is audited `egress_blocked`; `cancel_all` aborts an in-flight LLM call.
- **T2. `net/llm_transport.py`.** `GatewayTransport(httpx.AsyncBaseTransport)` maps a request to `gateway.request(method, url, headers, content, timeout, purpose="llm")` and returns an `httpx.Response`. `make_llm_client(gateway) -> httpx.AsyncClient` builds the client (`trust_env=False`, `follow_redirects=False`).
  - Tests: headers and body pass through; the `Authorization` value never reaches logs or audit; the env proxy is ignored.
- **T3. Secrets.**
  - `core/secrets.py`: add the four names from the Global Constraints, with validation (`openai.api_key` must be non-empty and contain no whitespace).
  - Tauri `app/src-tauri/src/secrets.rs` and `lib.rs`: add `set_openai_key`, `remove_openai_key` and `openai_key_status`, mirroring the Alpaca commands (Keychain item `quantora.openai`). A restarted engine reads it.
  - Rust unit tests and engine tests: the secret is redacted from logs and exception text, and its audit entry carries the name only.
- **T4. Settings and migration.**
  - `core/settings.py`: add `llm_backend` (`api_key` | `chatgpt`, default `api_key`), `llm_models`, `llm_prices`, `budget` (month, run, call, day caps), `llm_confirm_each_run` (default true) and `llm_max_input_chars`, all with patch models.
  - `store/migrations/app/007_llm.sql`: an `llm_calls` ledger (`id, ts, backend, model, tier, purpose, research_id, input_tokens, cached_tokens, output_tokens, reasoning_tokens, cost_usd_micros, status (ok|refused|failed|cached), error_code`) and `llm_cache`.
  - The audited write goes through `update_settings` only.
- **T5. `cost/`.**
  - `prices.py`, `ledger.py`, and `manager.py` with `estimate`, `reserve` (an async context manager), `settle` and `spend(period)`. Reservations are thread-safe and released on cancel or failure.
  - Tests:
    - a cap boundary (exactly at the cap passes, one micro over is refused);
    - month rollover in the display time zone;
    - concurrent reservations cannot overspend;
    - a cached hit costs 0;
    - a missing price is refused;
    - the ChatGPT token and request caps.
- **T6. `llm/` client and routing.**
  - `llm/backends.py`: `ApiKeyBackend`. `llm/client.py`: `LlmClient.call(purpose, messages, schema|tools, research_id) -> LlmResult(structured, tool_calls, usage, cost, cached)`. The order is route → minimise check (size cap) → cache lookup → reserve → `ChatOpenAI` call → settle → audit.
  - Errors map to `EngineError`s with plain-language messages:
    - `llm.offline`, `llm.needs_hybrid`, `llm.no_credentials`, `llm.auth_failed`, `llm.rate_limited`, `llm.refused_schema`, `cost.budget_exceeded`;
    - plus `llm.payload_too_large`, raised when a payload exceeds `llm.max_input_chars`.
  - `tests/llm/fakes.py` holds the scripted Responses fixtures. Tests cover the env-key canary, the LangSmith-off check and the socket guard.
- **T7. Context and routes.**
  - `context.py`: own `CostManager` and a lazy `LlmClient`. `stop()` cancels calls in flight.
  - Routes in `api/routes/llm.py`:
    - `GET /llm/status` (backend, credential present, mode allows, tier ids, priced);
    - `GET /llm/usage?period=day|month` (spend, calls, caps, by model);
    - `POST /llm/test`: one minimal light call, with confirmation, cost shown.
  - Publish `llm.usage` on the event bus after each settle. Regenerate the OpenAPI types.
- **T8. Docs.** Add the LLM egress and secrets to `SECURITY.md`, the LLM footprint to `HARDWARE.md`, and the price-table staleness to `KNOWN_LIMITATIONS.md`.

**Done when:** an end-to-end respx test drives hybrid mode, the key secret and one light call, and shows the ledger row, the audit row, the `llm.usage` event and the spend; sync and offline mode refuse it with no socket opened.

---

## 4B — Structured analytical tools and evidence (branch `feat/phase4b-tools`)

**Goal:** a fixed registry of read-only tools that wrap existing engine services and return compact, citable evidence.

- **T1. Registry (`research/tools.py`).**
  - `Tool(name, description, params_model, run(ctx, params) -> list[Evidence], estimate(params) -> ResourceEstimate)`. Each tool's JSON schema comes from its pydantic model (strict, `additionalProperties: false`).
  - Tools call the **same service functions the routes use**, not HTTP and never the filesystem:
    - `data_coverage` (`data/coverage`, `GET /issues` logic) → observed;
    - `price_summary` (`read_bars` aggregated: last, range, returns by window, gaps) → observed/calculated;
    - `indicators` (`analysis/service` with the `registry` ids; at most 8 indicators, only the latest values plus a short tail) → calculated;
    - `volume_stats` (`analysis/stats`) → calculated;
    - `levels`, `patterns` and `mtf` (`analysis/levels`, `patterns`, `mtf`) → calculated;
    - `regimes` and `correlation` (`analysis/regimes`, `relationships`) → statistical_estimate;
    - `forecast` (enqueues the existing forecast task through `ModelManager`, waits for it, then reads `store/forecasts`) → model_forecast;
    - `forecast_track_record` (`GET /evaluations` logic) → statistical_estimate.
  - Scanner runs are not a tool in Phase 4 (a large scope).
- **T2. Summaries (`research/summaries.py`).** One deterministic compressor per tool: a fixed key order, values rounded to the instrument's tick or 4 significant figures, `as_of_ms`, quality flags carried through, and a byte cap per tool (default 2 KB). The functions are pure and unit-tested with golden JSON.
- **T3. Evidence store.**
  - `store/migrations/app/008_research.sql`: the research tables shared with 4C:
    - `research_sessions(id, title, created, updated)`;
    - `research_runs(id, session_id, question, plan_json, status, backend, models_json, settings_json, cost_usd_micros, started, finished)`;
    - `research_evidence(...)` as in D6;
    - `research_reports(run_id, report_json, rendered_md, validator_json)`;
    - `research_messages(session_id, role, content, run_id, ts)`.
  - Retention: the last 200 runs, or 256 MB.
  - `research/store.py` holds the CRUD functions.
- **T4. Correlated-evidence tags.** Each indicator in the analysis `registry` gets a `family` (trend, momentum, volatility, volume, structure). The validator uses it to stop correlated evidence being counted as independent confirmation (§6.9).

**Tests:** each tool on fixture data in a tmp DuckDB; the schema is strict; the size cap holds; a `forecast` tool run under Economy never has two models resident (asserted on `ModelManager` state); a flagged bar's quality flags reach the evidence.

---

## 4C — Orchestrator, validator, report and history (branch `feat/phase4c-orchestrator`)

**Goal:** a natural-language question becomes a stored, validated, cited report through the fixed pipeline (D7).

- **T1. Plan (`research/plan.py`).**
  - `ResearchPlan` (strict schema): `{question_type (overview|trend|volume|forecast|compare_models|data_quality), instrument (resolved from the instruments table only), timeframes ≤ 3, horizon, tools[] (from the registry), needs_reasoning: bool, missing: [str]}`.
  - Intent comes from an LLM light call. It is validated against the registry, the local instruments and coverage. An unknown symbol becomes `missing`; there is no fetch.
  - The deterministic parser (D8) covers the same question types from keywords and is used when the LLM is unavailable.
- **T2. Resource plan.** `estimate_plan(plan, profile, pressure, loaded_models) -> ExecutionPlan(steps, concurrency, est_peak_mb, est_cost_usd, skipped[reason])`.
  - Forecast models are ordered with any already-loaded model first.
  - Under Economy or pressure, a model that does not fit is skipped, not run anyway, and the skip is recorded.
- **T3. Analysts (`research/analysts.py`).** Technical, Volume and Forecasting are deterministic functions that turn tool calls into `Finding(statement_template, evidence_ids, direction, strength)`. No LLM.
  - The Forecasting Analyst computes model disagreement: median spread and band overlap between models over the horizon, plus agreement on direction, with each model's track record attached.
- **T4. Validator (`research/validator.py`).** Deterministic rules come first. Each produces a `Concern(code, severity, evidence_ids, text)`:
  - stale data: the coverage end is older than 2 bars of the timeframe, or than the last session;
  - coverage gaps and data issues;
  - `small_sample` and an uncalibrated forecast;
  - model disagreement above a threshold;
  - correlated families counted twice;
  - possible leakage: any evidence `as_of_ms` later than the run's `as_of`;
  - a missing requested tool.

  After the report, `claim_check` verifies every claim cites existing evidence ids and that its wording passes the honesty filter. An LLM light call runs only when `needs_reasoning` is set. A claim that fails is removed and listed in "Limitations".
- **T5. Report (`research/report.py`).**
  - The `Report` schema follows §10 sections 1–9 and 12–17. Sections 10–11 (fundamentals, news) are marked "Not available until Phase 5", never invented.
  - Every section is `{claims: [{text, kind: fact|interpretation, evidence_ids}]}`.
  - The LLM reasoning call receives only the plan, the findings, the evidence summaries and the concerns. The output is checked against the schema. If it fails, there is one repair attempt with the error, then the template report (D8) with a note.
  - `rendered_md` is built locally from the JSON.
- **T6. Task (`research/task.py`).**
  - Register a `research_run` handler (interactive priority). The step order is fixed, and a `checkpoint` follows each step with the completed evidence ids, so a resume skips finished steps and does not re-pay for LLM calls (they hit the cache, D5).
  - When `llm_confirm_each_run` is set, the run enters `awaiting_confirmation` with `{payload_preview, est_cost, est_peak_mb, steps}` before the first LLM call.
  - Offline mid-run → `TaskInterrupted`.
  - A follow-up question in the same session may reuse that session's evidence when the dataset coverage end has not moved.
- **T7. Routes (`api/routes/research.py`).**
  - `POST /research` → `202 {task_id, run_id, session_id}`. It refuses with 409 `research.busy` when a run is already active; the limit is one active run.
  - `GET /research/sessions`, `GET /research/sessions/{id}` (messages), `GET /research/runs/{id}` (plan, steps, evidence, report, validator, cost), `POST /research/runs/{id}/confirm`, `POST /research/clear`.
  - Events: `research.step {run_id, step, state}`.
- **T8. Stored-for-reproducibility record.** Each run stores the model ids, the tier routing, the price `as_of`, the profile, the network mode, the tool params, the dataset coverage at `as_of`, and the engine git commit (§10, last line).

**Tests:**
- golden end-to-end runs with scripted LLM fixtures, one per question type;
- the offline template path;
- budget exhaustion mid-run: the run completes with the local report, and the refusal is recorded;
- pause, resume and restart recovery with no second charge;
- a hallucinated evidence id is stripped;
- the honesty filter;
- skipped models are listed;
- Economy never has two models resident;
- the socket guard over a full run.

---

## 4D — Research UI and cost visibility (branch `feat/phase4d-research-ui`)

**Goal:** the owner asks questions, sees the plan and cost, confirms, and reads a cited report and its history.

- **T1. Research screen** (`app/src/screens/Research/`, a new rail item). It is a conversation, and each assistant turn is a run card showing:
  - the plan;
  - live steps from `research.step`;
  - the confirmation panel: the payload preview, which can be expanded to the exact JSON summaries; estimated cost and memory; Confirm and Cancel;
  - the report.

  The asset picker defaults to the open asset.
- **T2. Report view.** §10 sections, with fact and interpretation styled apart. Each evidence chip opens a side panel showing its summary, source, `as_of` and quality flags, and opens the Asset chart at that dataset. A "Skipped or reduced" and a "Limitations" box are always shown. Models, prices and settings sit in a collapsible footer. The report can be exported as Markdown through the existing export path.
- **T3. History.** Sessions in a list, searchable by question text; a run can be re-opened read-only, and the history can be cleared with a confirmation.
- **T4. Settings → AI section.** This replaces the "OpenAI budget — available in Phase 4" placeholder. It holds:
  - the backend choice (API key, or ChatGPT if 4E has shipped);
  - set and remove the key through the Tauri commands; the key is never echoed;
  - the tier model ids;
  - the price table with its `as_of` date and an editing warning;
  - the caps;
  - confirm-each-run;
  - max payload;
  - "Test connection" (`POST /llm/test`).
- **T5. System Monitor.** An OpenAI usage panel: today and this month against the caps, calls by model, and the last refusal. The network-mode control explains that AI needs Hybrid.
- **T6. Copy.** All strings go through the copy files, with the banned-words lint extended to the research copy. Accessibility: run cards are a live region, and every chip and button has a label.

**Tests:** Vitest for each component state (no key, sync mode, awaiting confirmation, budget exceeded, offline local report, skipped model); the e2e harness against a fake engine; the existing scripts-boundary test.

---

## 4E — ChatGPT sign-in backend, opt-in (branch `feat/phase4e-chatgpt-auth`)

**Goal:** the owner can choose "Sign in with ChatGPT" and run research on their subscription, within the same gateway, audit and cap rules.

**4E-S2. Spike, gating the whole sub-phase.** Record each finding as a ruling:
- (a) which package and module implement LangChain's `openai_codex` provider, and whether its auth can be used as a library outside the Deep Agents CLI, or needs Quantora's own PKCE flow;
- (b) the exact hosts for authorise, token, refresh and inference;
- (c) which models are available, and whether `with_structured_output` and tool calls work on them;
- (d) the token lifetime and refresh behaviour;
- (e) OpenAI's current terms for using ChatGPT sign-in from a third-party desktop app. The **owner** reads the terms and decides; the spike only collects the links and facts.

**Fail path:** if (e) says no, or (a)–(c) cannot be met, 4E stops. The API-key backend remains, and the UI hides the option.

**Tasks (only after S2 passes)**
- **T1. Hosts.** Add the S2 hosts to `LLM_HOSTS`, tagged `chatgpt`, allowed only in Hybrid and only when `llm_backend == "chatgpt"`.
- **T2. Sign-in.** The Tauri shell opens the system browser for the PKCE authorise URL and receives the code on a loopback redirect (`127.0.0.1`, an ephemeral port, a `state` check, single use). It passes the code to the engine over stdin (`oauth.code`). The engine exchanges the code through the gateway, so the exchange is audited.
- **T3. Token custody.**
  - The engine holds the tokens in `SecretStore` only.
  - After an exchange or a refresh, the engine sends them to the shell for Keychain storage over a **new engine→shell control line**: stdout `SECRET {json}`. This amends the "stdout carries only `READY`" rule; record it as a ruling, and document in `SECURITY.md` that stdout is a private pipe.
  - The shell stores the tokens and never shows them to the webview.
  - The engine refreshes the access token before it expires, through the gateway.
  - Sign-out removes the tokens from the Keychain and the engine.
- **T4. Backend.** `ChatGptBackend` in `llm/backends.py` builds `ChatOpenAI` (or the S1 fallback client) with the S2 base URL and bearer. Cost is `cost_usd_micros = 0` with `billing = "subscription"`. Caps are on tokens and requests (D4). A usage-limit response from the service maps to `llm.quota_exhausted` with a plain hint.
- **T5. UI.** Settings → AI → "Sign in with ChatGPT" shows the account email if the token carries it, plus sign out. Usage shows tokens and requests, not dollars.

**Tests:** the PKCE `state` and verifier; loopback single use; token rotation; refresh before expiry; tokens absent from logs, audit and webview IPC; the backend switch takes effect without a restart; sync mode refuses.

---

## 4F — Closing benchmark, docs and review (branch `feat/phase4f-close`)

- **T1. Benchmark** (`engine/bench/phase4_workload.py`, a smoke version in `make test`). It runs a full `POST /research` "forecast" question on Economy in a tmp data folder, with scripted LLM responses and real local models where their weights are present. It samples `phys_footprint` and asserts one resident model at a time and peak ≤ the Economy budget. Results go to `engine/bench/results/phase4f/`, with `git_commit` and `git_dirty` recorded.
- **T2. Review.** `docs/PHASE4_REVIEW.md` maps each Phase 4 deliverable and completion criterion to done, partly or deferred, with evidence (the Phase 3 review format). Then one fix wave.
- **T3. Spec and docs.**
  - Amend `PRODUCT_SPEC.md` §5.5 (the L2 wording); add an ADR in `docs/adr/` for LangChain plus our own state machine (L1).
  - Update `ARCHITECTURE.md` (the `llm/`, `cost/` and `research/` boxes), `SECURITY.md`, `DATA.md` (evidence kinds in reports), `PROGRESS.md`, `KNOWN_LIMITATIONS.md` and `CLAUDE.md` (status and new invariants: LLM hosts, the cost flow, the `SECRET` stdout line).
- **T4. `VERIFICATION.md` owner checks.**
  - The live OpenAI check script.
  - A real research run in Hybrid mode, compared against the Cost Manager.
  - Offline-mode research gives the local report and opens no connections (Little Snitch or `nettop`).
  - A sync-mode refusal.
  - A budget cap hit.
  - ChatGPT sign-in, if 4E shipped.
  - A 16 GB Economy run.
  - VoiceOver on the Research screen.

## Critical files

- **Modified:**
  - `engine/quantora_engine/net/gateway.py`, `core/secrets.py`, `core/settings.py`, `context.py`, `api/app.py` (router), `analysis/registry.py` (families);
  - `app/src-tauri/src/secrets.rs`, `lib.rs`, `supervisor.rs` (4E stdout line);
  - `app/src/screens/Settings/`, `SystemMonitor/`, and the shell rail;
  - `engine/pyproject.toml` and `uv.lock`, `Makefile` (`live_llm` marker).
- **New:**
  - `engine/quantora_engine/{llm,cost,research}/`, `net/llm_transport.py`, `api/routes/{llm,research}.py`;
  - migrations `007_llm.sql` and `008_research.sql`;
  - `app/src/screens/Research/`;
  - `tests/{llm,cost,research}/`, `tests/live/openai_live_check.py`.
- **Reused:**
  - `EgressGateway.request` and `cancel_all`;
  - `ResourceManager.lease` and `PressureMachine`;
  - `TaskQueue` (`checkpoint`, `wait_for_confirmation`, `TaskInterrupted`);
  - `ModelManager` and the forecast task;
  - `store/forecasts.py` (outcomes and evaluations);
  - `analysis/service.py`, `stats.py`, `levels.py`, `patterns.py`, `mtf.py`, `regimes.py`, `relationships.py`;
  - `data/coverage`, `data/quality`;
  - `update_settings` and `set_network_mode`;
  - the Alpaca Keychain and stdin secret path;
  - the `tests/live/alpaca_live_check.py` pattern.

## Verification

- At the end of each sub-phase: `make lint` and `make test` are pristine. The app runs lint, Vitest and the e2e suite. `tests/test_no_raw_http.py` and the new socket guard are green.
- 4A: a respx end-to-end call shows the ledger, audit, event and spend agreeing; sync and offline refuse the call with zero sockets opened.
- 4C: golden runs for each question type, plus the offline template run, budget exhaustion, and resume with no second charge.
- 4D: open the app with `preview_start`, run a scripted question against the fake engine, then screenshot the confirmation panel, the report with evidence chips, and the usage panel.
- 4F: the benchmark JSON shows one resident model at a time and peak ≤ Economy; the owner runs the live checks listed in `VERIFICATION.md`.
