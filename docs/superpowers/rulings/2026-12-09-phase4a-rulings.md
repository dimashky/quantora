# Phase 4A rulings

## Spike 4A-S1 (LangChain footprint and transport)

Ruling: spike 1 pass. Measured on this Mac with `engine/bench/phase4a/spike1_langchain.py`
(three runs, a fresh process each, `phys_footprint` delta of importing `langchain_core` and
`langchain_openai`): 81.8, 82.7 and 86.0 MB, against the 120 MB gate. Result file:
`engine/bench/results/phase4a/spike1_langchain.json`. Consequence: LangChain stays, imported
lazily inside `quantora_engine/llm/` only.

Facts the client relies on (all checked against respx, no network):

- `ChatOpenAI(model, api_key=<explicit>, http_async_client=<gateway client>, max_retries=0,
  use_responses_api=True, store=False)` sends every request through the gateway transport.
  The `OPENAI_API_KEY` environment value was not used (canary absent).
- `with_structured_output(Schema, method="json_schema", strict=True)` sends
  `text.format = {type: json_schema, strict: true}`; `include_raw=True` returns the raw
  message, whose `usage_metadata` carries `input_tokens`, `output_tokens`,
  `input_token_details.cache_read` (cached tokens) and `output_token_details.reasoning`.
- `output_tokens` includes reasoning tokens, so cost is fresh input, cached input and output.
- The SDK wraps any transport exception in `APIConnectionError`; the client unwraps
  `__cause__` to recover the gateway's `EngineError`.
- `langchain-openai` pulls in `langsmith` (which depends on `requests`). Tracing is forced off
  in `llm/__init__.py` before any import, and the raw-http test only scans Quantora's own code.

## Spike 4A-S3 (model ids and prices)

Ruling: spike 3 not run. It needs the owner's key. `tests/live/openai_live_check.py` is the
owner-run script. Until the owner runs it and fills the price table, tier model ids are empty,
a call fails with `llm.model_unknown`, and the UI says "Choose a model".

## Decisions made while building

- **R1.** The gateway gains `request_llm` (keyword-only `llm_hosts`), separate from `request`.
  `request` still refuses LLM hosts in every mode. Sync refuses with `network.llm_needs_hybrid`.
- **R2.** The gateway retries a 429 or 5xx on an LLM call like any other request; the cost hold
  covers one call, and a failed attempt costs nothing.
- **R3.** Settings stay flat. Nested values (`llm_models`, `llm_prices`, `budget`) are replaced
  whole by a PUT, like any other key.
- **R4.** Dollar caps are stored as USD floats and compared in integer micro-dollars. A price in
  dollars per million tokens equals micro-dollars per token.

## Phase 4B (tools and evidence) rulings

- **R5.** Indicator families already exist on `IndicatorDef.family` (trend, momentum, volatility, volume), so 4B-T4 adds nothing to the registry. `indicators` evidence carries each column's family for the validator. Structure evidence (levels, patterns) is its own family at validator level.
- **R6.** Tools call the route handlers themselves (`post_stats`, `post_series`, `get_forecast` ...), not HTTP. Leases, limits and errors stay the routes' own, and no analysis logic is copied.
- **R7.** A window is "the latest N stored bars" of one dataset (`read_latest`), so `as_of_ms` is the last bar's open time and nothing after it can be read.
- **R8.** `price_summary` counts every flag kind on the window as `kind:count` quality flags.
- **R9.** Summaries round to 4 significant figures, cut lists to 8 (keeping `<key>_total`), and are fitted to 2 KB; a cut is named in `reduced`. This is the tool's own summary, not a trim of an outbound payload.

## Phase 4C (orchestrator) rulings

- **R10.** Awaiting-confirmation tasks are not "active" in `TaskQueue.active`, so the one-run limit and the confirm route use `research.task.live_runs`, which reads unfinished research tasks from the tasks table, a confirmation wait included.
- **R11.** `context.py` registers the `research_run` handler with a local import, because the research tools import the API routes, which import `context`.
- **R12.** The honesty filter is a word list plus an evidence-id check, applied after the report is written (model or template). A fact that cites model output or an estimate is reclassed as interpretation. A model `claim_check` call is not made: the deterministic checks cover it with no extra cost.
- **R13.** Deferred: a socket-guard test over a full run, and a pause/resume no-second-charge test. The model cache makes a resumed call free, but this is covered only by the 4A cache tests.
