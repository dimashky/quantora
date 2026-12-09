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
- **Kronos facts.** MIT code and weights. The base weight file is 409264008 bytes. Quantora keeps at most 512 bars of context. Official `sample_count` averages its samples, so the adapter draws with `sample_count` 1. The phase 3B section has the pin and the measurements.
- **Orchestrator (Phase 4):** calls tools only through engine APIs, never the filesystem. All OpenAI traffic goes through the EgressGateway under the Cost Manager's budget.

## Engine facade (phase 3A)

The engine loads one worker process per model and holds one residency lease until that process exits. The wire protocol is JSON lines plus Arrow IPC files. `queued` means a request is waiting for a slot, the pool, or the lane. On the fake worker, a forecast round trip measured p50 0.394 ms and p99 2.027 ms, the largest Arrow array round trip 7.921 ms, and spawn-to-ready 227 ms (Apple M3 Pro, 18 GB, macOS 27.2.1, `engine/bench/results/phase3b/spike4a_protocol.json`, commit `ab32ddd`). That file is a protocol measurement on a fake worker.

## Kronos-base (phase 3B)

`kronos-base` runs the official Kronos code in `engine/workers/kronos/`. The engine process does not import torch. Samples are draws from the model. They are not calibrated probabilities.

**Pin.** Vendored tree `model/` and `LICENSE` only, byte-identical to `shiyu-coder/Kronos` commit `67b630e67f6a18c9e9be918d9b4337c960db1e9a`. `vendor_tree_sha256` is `5a0704cdd708803d8fc6b518f7477d5e207a0f83fc38156c4e867de6f46ea4eb`. The licence file is MIT. Weights stay on the catalog revisions: `NeoQuasar/Kronos-base` `2b554741eca47781b64468546e77fef3e85130e6` (`model.safetensors`, 409264008 bytes, SHA-256 `abff193acab6db1a0368e9773e75799d11403b6d054ee6d5f0a11aeabc5f4b83`) and `NeoQuasar/Kronos-Tokenizer-base` `0e0117387f39004a9016484a186a908917e22426` (`model.safetensors`, 15842368 bytes, SHA-256 `59d85f6af76a2c3b8240ea06cb21db4213b4eeca053f246b23e29cf832fc6bee`). The worker lock resolved torch 2.15.0. These measurements read the existing cache `QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub`. Weights were not downloaded for them.

**Context.** `max_context` is 512 and `min_context` is 1. The engine and the adapter reject a context over 512 bars. Official `predict` on 513 bars does not raise, and that output differs from the last 512 bars of the same window (max abs diff 41.75; Apple M3 Pro, 18 GB, macOS 27.2.1, `engine/bench/results/phase3b/spike3_contract.json` key `a_513`, commit `988d81d`). A flat window is finite and is accepted. The platform context cap is 2048 so Chronos-Bolt can use its own window. Kronos stays at 512.

## Chronos-Bolt small (phase 3D)

`chronos-bolt-small` runs `ChronosBoltPipeline` in `engine/workers/chronos/`. The engine process does not import torch, transformers, or chronos. The result is the trained quantile levels of the close. It is not a set of sample paths, and the requested sample count is not used.

**Pin.** `amazon/chronos-bolt-small` revision `772f3d25d38aec6d914c8949dab4462e2d46f5d8`. `config.json` is 1121 bytes, SHA-256 `9ca0ebbe049ccebacb0546361e8aa728f0cf104cd18d1838d78d296aa317bd21`. `model.safetensors` is 190888824 bytes, SHA-256 `06a6a19bbe74bc10a9cd193bd4bf2bf638ae07f7e0d51653ae7ab8ea968a21dd`. Code and weights are Apache-2.0. Package `chronos-forecasting` 3.0.0. Torch 2.15.0. `context_length` 2048. `prediction_length` 64. Levels 0.1 through 0.9. Catalog `peak_mb` is 648. Evidence: `engine/bench/results/phase3d/spike5_alternative.json`.

**Draws.** Official `sample_count=5` returns one path. That path is not the mean of five single draws (max abs 15774.09; same file, key `e_samples`). The adapter calls official `predict` and `predict_batch` with `sample_count` 1, so each row is one draw. The distribution gate passed on the three fixtures in `e_samples`, so `predict_batch` is allowed when a batch has more than one row. A same-seed batch row is not equal to a single call. `SAMPLE_BATCH` is 1 on economy, balanced and performance because MPS peaks at batch 5 and batch 10 for short contexts exceed those profile budgets (`engine/bench/results/phase3b/spike2_memory.json`, commit `988d81d`). That cap is a memory cap. The distribution gate passed.

**Seed.** `seed_for(run_seed, first_sample)` is `(run_seed * 0x9E3779B1) ^ (first_sample * 0x85EBCA6B)` masked to 31 bits. On this machine (Apple M3 Pro, 18 GB, macOS 27.2.1, same spike 3 file, key `f_seed`): a seeded CPU repeat matches, a seeded MPS repeat matches, and `torch.manual_seed` alone matches `torch.manual_seed` plus `torch.mps.manual_seed` on MPS. Two unseeded CPU runs differ. A seeded CPU draw and a seeded MPS draw differ (max abs 48170.8). With `sample_batch` 1, each sample uses `seed_for(run_seed, sample_index)`. A batch of more than one row is seeded from its first sample, and the evidence records the batch sizes actually used. A repeat matches on the same backend and the same partition.

**Product path.** A forecast posted through the engine, including the worker process beside it, is measured in [HARDWARE.md](HARDWARE.md) under Phase 3F. The engine pid does not include the worker.

**Device, load, release.** `backend: "auto"` prefers MPS. `"cpu"` stays on CPU. The worker uses `mps` when that device is requested and `torch.backends.mps.is_available()`; otherwise it loads on CPU and records `Fallback` from `mps` to `cpu` with `reason_code` `mps_unavailable`. A fallback restarts the whole run. Cold CPU import and load in spike 3 `cpu_load`: import 0.224 s, load 1.966 s (same machine, commit `988d81d`). After torch is already imported, `g_cost` records load 1.674 s on CPU and 1.939 s on MPS. Per-cell import and load are in [HARDWARE.md](HARDWARE.md). Unload exits the worker. A clean exit of cell `cpu-c128-h1-b1` left the pid gone and reclaimable memory 44236800 bytes lower (same machine, `spike2_memory.json` key `memory_returned`, commit `988d81d`). Catalog `peak_mb` is 2072, the ceiling in MiB of `mps-c512-h120-b1` peak 2172291040 bytes. Residency is 2590 MiB (`ceil(2072 * 1.25)`), inside Economy's 3072 MiB. This machine has 18 GB. It is not a 16 GB machine. The 16 GB figure stays budget-argued, and the real 16 GB run remains an owner check.
