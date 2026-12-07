# Model lifecycle and seams for later phases

Source: design §8.

- **Evidence taxonomy (spec §3.5):** `observed | calculated | historical_observation | model_forecast | statistical_estimate | ai_interpretation | assumption`. Every engine value carries `{kind, source, as_of, version}`. In Phase 1, bars are `observed` with source and coverage attached.
- **AnalysisEngine (Phase 2):** pure functions over Arrow tables, `compute(instrument, tf, range, params) -> (pa.Table, EvidenceMeta)`. Results are cached by `(input coverage hash, params, engine version)`, run under leases, and calculate incrementally.
- **ForecastModel (Phase 3):**
  ```python
  class ForecastModel(Protocol):
      info: ModelInfo  # id, variant, version, checkpoint sha256, licence, max_context, uses_volume
      def estimate(self, req: ForecastRequest, backend: Backend) -> ResourceEstimate: ...
      def load(self, backend: Backend) -> None: ...         # Backend = "mps" | "cpu"
      def forecast(self, req: ForecastRequest, cancel: CancelToken) -> ForecastResult: ...  # N sample paths
      def unload(self) -> None: ...
  ```
- **State machine (spec §8.5):**
  ```
  not_installed → installed(unloaded) → loading → ready ⇄ running → unloading → installed
                                     ↘ failed (from any state)
  ```
- **Scheduling.** The ModelScheduler is the ResourceManager with `kind=model` leases, a slot count per profile and an idle-unload timer.
- **Isolation.** Each model runs in its own worker process with its own environment. That isolates Kronos's pinned dependencies, and on unload the process exits, so MPS and CPU memory return to the OS.
- **Fallback.** If MPS fails, the model falls back to CPU and the fallback is recorded in the result. A model is never swapped for a smaller variant unless the user's settings allow it, and any swap is disclosed.
- **Integrity.** Downloaded checkpoints are checked against a pinned SHA-256.
- **Kronos facts.** MIT code and weights, 409 MB F32 base weights, at most 512 bars of context (over-long context is rejected, not truncated), `sample_count` averages its samples, so forecast distributions come from looping single-sample runs.
- **Orchestrator (Phase 4):** calls tools only through engine APIs, never the filesystem. All OpenAI traffic goes through the EgressGateway under the Cost Manager's budget.

## Engine facade (phase 3A)

The engine loads one worker process per model and holds one residency lease until that process exits. The wire protocol is JSON lines plus Arrow IPC files. `queued` means a request is waiting for a slot, the pool, or the lane. Kronos-base has no runner until plan 3B (`models.no_worker`).
