# Phase 3B: the official Kronos adapter — design addendum

Status: written 2026-12-07 from the owner's 3B handoff, which stands as the approved brief. Builds on `2026-12-07-phase3a-models-design.md` (binding where this addendum is silent; **wins over the handoff where they differ**) and `docs/superpowers/rulings/2026-12-07-phase3a-rulings.md` (R1 to R8 stand, including R1: arrays are Arrow IPC files, not `.npy`, which overrides 3A design D9).

This addendum records decisions and gaps found in the binding documents. It is short on purpose. It adds no scope: the handoff's IN and OUT lists decide that.

## 1. Intent and scope

3B makes `kronos-base` real: the official Kronos code, pinned and vendored, running in its own worker process with its own environment, loading and forecasting through the 3A platform (`ModelManager`, `/models/kronos-base/load`, `forecast_run`) on MPS first and CPU as the reference, with the fallback recorded.

IN: worker environment and vendored tree (T1); the 3A leftovers spikes 3, 2 (rest) and 4 (M0); the adapter (T2); the engine side: catalog worker, real input builder from stored bars, evidence fields (T3); real-model tests (T4); Kronos-specific sizing and pressure behaviour (T5); docs and owner checks (T6).

OUT, named so nothing absorbs it: forecast storage and history, baselines, evaluation (3C); Chronos (3D); every screen (3E); the full benchmark and the final docs pass (3F); Kronos-small and Kronos-mini; fine-tuning; model weighting; any public forecast route (3A D10 stands); an unofficial MLX port.

## 2. Gaps and facts found in the code and documents

| # | Fact (where) | Consequence |
|---|---|---|
| 1 | `ModelManager.load` and `_spawn` raise `models.no_worker` for any spec whose `worker != "fake"`, and `_spawn` always starts `sys.executable -m quantora_protocol.fake` (`models/manager.py`). | A `worker_command(spec)` in `models/registry.py` returns interpreter and arguments (fake: engine interpreter; `kronos`: `engine/workers/kronos/.venv/bin/python -m quantora_kronos`). A missing environment is `models.env_missing`, not `no_worker`. |
| 2 | `ModelManager.forecast(request, values, channels)` takes an array from the caller and `prepare_input` invents timestamps with `arange` and zero flags (`models/manager.py`). Nothing reads stored bars. | A real input builder `load_context` reads stored bars with `read_bars(before=as_of+1, limit=context_bars)`, `flag_page` and the dataset's coverage row. `forecast_run` uses it when no stashed array is given. The stash path stays for the fake-worker tests. |
| 3 | `ModelInput` has no turnover, no timezone and no per-kind flag counts; `ForecastEvidence` has no versions, device, batch partition or turnover disclosure (`models/inputs.py`, `models/contract.py`). | Both gain those fields, all with defaults, so the 3A tests stay valid. |
| 4 | `ForecastParams` carries no timezone (`quantora_protocol/messages.py`). Kronos derives minute, hour, weekday, day and month from the timestamps it is given (`calc_time_stamps` at the pin), so the wall clock matters. | `ForecastParams` gains `tz: str = "UTC"`. The engine sends epoch milliseconds (UTC); the worker converts to naive wall clock in that zone. Still the same protocol, version 1; this is the only protocol change. |
| 5 | The official `predict` fills a missing `volume` and `amount` with zeros and derives `amount = volume × mean(OHLC)` when only `amount` is missing (`model/kronos.py` at the pin). Its autoregressive loop truncates an over-long context to the last `max_context` tokens without saying so. `sample_count` averages the samples. `predict_batch` runs rows independently and does not average when `sample_count=1`. | The adapter never passes more than 512 bars (rejects, never truncates). It calls the official `predict` and `predict_batch` unmodified, with `sample_count=1`, so every row is one draw. "The model derived the turnover" is the true statement when volume is sent and turnover is not. |
| 6 | The vendored import path is `from model.module import *` with `sys.path.append("../")`, and `from huggingface_hub import PyTorchModelHubMixin` (`model/kronos.py`). The requirements file pins `einops==0.8.1`, `huggingface_hub==0.33.1`, `pandas==2.2.2`, `safetensors==0.6.2`, `tqdm==4.67.1`. | The vendored tree is `engine/workers/kronos/vendor/` with a top-level `model/` package and `LICENSE`; the adapter puts `vendor/` on `sys.path`. The worker lock pins the same versions. `from_pretrained` on a local directory loads `model.safetensors` from it and makes no network call (checked with Context7 docs for huggingface_hub, then measured in M0). |
| 7 | The weights are laid out as `<data>/models/kronos-base/<revision>/{config.json,model.safetensors}` with two revisions (model, tokenizer) (`models/install.py`). `weights_dir` in `init` is `<data>/models/kronos-base`. | The adapter holds the two pinned revisions in `quantora_kronos/pins.py` (no torch import) and a default-suite test asserts they equal the catalog. |
| 8 | The engine venv has no torch, so `pytest -m model` run from `engine/` cannot import the adapter. | Real-model tests drive the real worker as a subprocess through `ModelManager`. Adapter logic that does not need torch lives in torch-free modules (`mapping.py`, `pins.py`, `errors.py`) that the default suite imports directly; `adapter.py` imports torch lazily inside `load`. |
| 9 | Derived equity 1h and 4h buckets open at 09:30 + k × length and are cut at the close; the 15:30 bucket is a 30-minute partial (`data/derive.py`). | Future opens for derived 1h and 4h are the distinct bucket starts of the future regular 30m opens. |
| 10 | `ruff check .` and `ruff format --check .` run over `engine/` and `mypy --strict` over `quantora_engine` and the protocol package (`Makefile`). | Ruff excludes `workers/kronos/vendor`. The torch-free adapter modules are added to the mypy targets; `adapter.py` is typed but its torch calls sit behind `Any` so mypy needs no torch stubs. |

## 3. The worker

**Layout** (`engine/workers/kronos/`): `pyproject.toml` (Python `>=3.12,<3.13`, path dependency `quantora-protocol`, torch and the Kronos pins), `uv.lock` (committed, with hashes), `vendor/` (official tree at the pin), `quantora_kronos/{__init__,__main__,pins,mapping,errors,adapter}.py`. `make setup-models` already loops over `engine/workers/*/` that have a `pyproject.toml` and a `uv.lock` and writes `.venv/.quantora-lock-sha`; 3B only adds the folder.

**Vendoring.** Fetched from `shiyu-coder/Kronos` at `67b630e67f6a18c9e9be918d9b4337c960db1e9a`; only `model/` and `LICENSE` are kept (the rest is figures, a web UI and fine-tuning code that never runs). The catalog `code` pin gains `vendor_tree_sha256`: SHA-256 over lines `"<relative path>\0<sha256 of file>\n"` for every vendored file in sorted order. A default-suite test recomputes it; any edit to a vendored file fails the build.

**Adapter flow.**
- `load(init)`: validate protocol version and that the two pinned revision folders exist under `weights_dir`; import torch and the vendored `model`; choose the device (`mps` if requested and `torch.backends.mps.is_available()`, else `cpu`, with a `Fallback{from:"mps", to:"cpu", reason_code:"mps_unavailable"}` in `ready`); build tokenizer and model from the local folders (`from_pretrained` on a directory, `eval()`); `KronosPredictor(model, tokenizer, device, max_context=512)`; report device, versions (python, torch, adapter = `quantora_kronos` version plus code commit), `load_ms`, and the worker's own `phys_footprint` (read with `proc_pid_rusage` through `ctypes`, no psutil). `outputs="sample_paths"`.
- `run(cmd, cancel)`: read `context` ([N,4] OHLC or [N,5] with volume), `timestamps` (int64), `future` (int64) and optional `turnover` with `read_array`; refuse N above 512, N below the catalog minimum, non-finite input, mismatched lengths (`bad_input`). Build the pandas frame (columns `open high low close` plus `volume` when present plus `amount` when turnover is present), naive timestamps in `params.tz`. Draw samples in batches of `params.sample_batch` (rows of one `predict_batch` call when M0 says batching is valid, otherwise single `predict` calls in a loop); check `cancel` before each batch; write each batch as `[count, H, 6]` float64 (`open high low close volume amount`); emit `batch`, then `done`. Output with a non-finite value is `bad_output`.
- Seeds: `seed_for(run_seed, first_sample)` in `mapping.py` (a fixed integer mix, 31 bits). Before each batch the worker seeds torch's CPU generator and, on MPS, `torch.mps.manual_seed`. With single-sample draws every sample has its own seed and the partition into batches cannot change a draw. If M0 admits batching, a batch is seeded by its first sample, and the evidence records the batch partition actually used, so a rerun with the same partition reproduces it.
- Errors: `RuntimeError` text naming MPS and an unimplemented operator is `mps_unsupported_op` (retryable on CPU); an out-of-memory error on MPS is `mps_oom` (retryable), on CPU `oom`; a Kronos `ValueError` is `bad_input`; a `NetworkAttempt` from the guard is `network_attempt`; anything else is `internal` with a short message, never data or paths from the user's folder.
- `release()`: drop the predictor, model and tokenizer; `gc.collect()`; `torch.mps.empty_cache()` when MPS was used. The process exit stays the real unload.

**Cancel** acts at a batch boundary (3A 5.5). How long a boundary is apart is measured (spike 4, real half); the cancel grace in `sizing.py` stays provisional unless that measurement replaces it.

## 4. The engine side

- **Catalog** (`models/catalog.py`): `worker="kronos"`; `vendor_tree_sha256` added to `ModelSpec`; `min_context` set from spike 3; `peak_mb` from M0 (a data-only commit), or the 3A value kept with a ruling when M0 cannot measure.
- **`registry.worker_command(spec)`** and `models.env_missing`. The manager passes the data root and the allowlisted environment exactly as for the fake.
- **`models/inputs.py` `load_context(...)`** (blocking, called through `asyncio.to_thread`):
  - Resolve the dataset: `source` from the request, else the coverage primary for `(instrument_id, tf)`; the coverage row also gives `volume_scope` and `turnover_kind`.
  - Read the newest `context_bars` bars at or before `as_of` (default: the newest stored bar), `adjust` as asked, `sessions` as asked; add flags; count flagged bars by kind.
  - Volume rule (3A 8.3): with `auto`, send volume only if no context bar carries the `missing_volume` flag. Measured zeros (`zero_volume`) are sent. Turnover is sent only when the dataset's `turnover_kind` is measured (crypto); equities send none, so Kronos derives one from volume and the evidence says `derived_by_model`.
  - Future timestamps: fixed-width timeframes and crypto by `bar_end_ms` (month-aware); equity 1m to 30m by `SessionCalendar.expected_bar_opens` over a window long enough for the horizon (`sessions` as asked); equity 1h and 4h from the future regular 30m opens bucketed at 09:30; equity 1D at 00:00 America/New_York of each following session day; equity 1W and 1M at 00:00 New York, stepped by calendar week and month from the last bar (labels for the model's time features, not exchange-verified session dates; stated in `KNOWN_LIMITATIONS.md`). A horizon the calendar cannot cover is `models.horizon_beyond_calendar`.
  - `ModelInput.tz` is `UTC` for crypto and the M0 winner for equities.
- **Evidence** (`ForecastEvidence`): adds `tz`, `turnover_kind` (`measured`, `derived_by_model`, `none`), `versions`, `device`, `sample_batches` (the sizes actually used), `first_bar_ts`, `last_bar_ts`, `flagged_counts`, `weights_revisions`, `code_commit`. `volume_scope` comes from coverage rather than from the source name. The wording scan covers every new string.
- **`forecast_run`** takes either a stashed array (tests) or reads the store; `submit_forecast_request(ectx, request)` queues the store-backed run. Still no public route.

## 5. M0: what is measured, and what each result changes

Scripts in `engine/bench/phase3b/`, results as JSON in `engine/bench/results/phase3b/`, each fact a `Ruling:` line in `docs/superpowers/rulings/2026-12-07-phase3b-rulings.md`. They run in the worker's own environment (T1 comes first, a reorder of the handoff's list recorded as ruling), against the vendored tree, with weights already in a local Hugging Face cache and a temporary data folder. No download, no key, no real data folder. MPS needs a run outside the agent sandbox, which hides Metal.

| Spike | Measured | Rule that follows |
|---|---|---|
| **3a** 513 bars | What the official code does (truncate or raise); whether its output equals the last-512 run at the same seed. | The engine and adapter reject over 512 either way. The ruling records the behaviour. |
| **3b** flat window | Output of an all-equal OHLC window and of a flat volume column (finite, constant, or error). | Sets `min_context` if short windows are unusable, and whether a flat window is refused. |
| **3c** timestamps | Same seed, same window, equity fixture with NY wall clock versus UTC wall clock; compared to the spread between two different seeds on the same input. DST change inside the window. | `ModelInput.tz` for equities. Default if the difference is inside seed noise: New York (the session's own hour is constant across DST), recorded as "not measurable". |
| **3d** volume | Close samples with real volume, zero volume, omitted volume; the `amount` derivation. Shift of the median close at the horizon divided by the cross-sample standard deviation. | Material if the shift exceeds 0.5 of the spread for the median fixture. Either way the note goes to `docs/DATA.md`. The engine rule from 3A 8.3 stays. |
| **3e** samples | `sample_count=5` against the mean of five singles at the same seeds (averaging confirmed); 50 draws as a loop of singles versus 50 draws as `predict_batch` rows, two-sample comparison of the close at the horizon (Kolmogorov-Smirnov statistic and asymptotic p, mean and standard deviation ratio) on three fixtures. | **Gate:** every comparison has p ≥ 0.01 and a standard-deviation ratio inside 0.8 to 1.25. If it fails, `sample_batch` is fixed at 1 in every profile and pressure acts through holds, slots and unloading only (3A §10). |
| **3f** seed | CPU twice in fresh processes (identical); MPS twice in fresh processes; seeding with `torch.manual_seed` alone versus with `torch.mps.manual_seed` as well; draws without a seed differ. | Whether the evidence may say "reproduces on the same backend" for MPS; if MPS is not identical it says CPU only. |
| **3g** cost | Time of one sample at horizons 1, 12, 48, 120, context 400 and 512, both backends, a least-squares `t = a + b·H`. | Constants for the cost model in `sizing.py` and the batch deadline. |
| **3h** output | Count of OHLC-invalid bars and negative volumes over at least 100 samples at horizon 48. | Counted in evidence, not repaired. |
| **2** memory | CPU horizon 120 at context 512 (batch 1 and Economy's), and the MPS grid: context {128, 512} × horizon {1, 48, 120} × batch {1, 5, 10}, and context 512, horizon 120, batch 25. Fresh process per cell, peak `phys_footprint` polled from outside every 50 ms; import, weights-load and first-run times; memory after a clean exit and after SIGKILL; `torch.mps.current_allocated_memory` and `driver_allocated_memory` against the footprint. | **Economy gate:** peak × 1.25 ≤ 3,072 MB at context 512, horizon 120 and Economy's `sample_batch`, for the backend Economy uses. Passing cells set `peak_mb`; failing ones lower `sample_batch` per 3A §10 or are stated as not supported. A cell that was not run is not claimed. |
| **4a** protocol (fake worker) | Round trip of 1,000 `init`-style messages and the largest array, spawn to ready, orphan check (engine SIGKILL, worker gone within 2 s). | Constants as 3A §10. |
| **4b** cancel (real worker, after T2) | Time from `cancel` to the `cancelled` message at horizons 1, 48, 120, requested at random moments; SIGKILL of the engine with the real worker resident. | Cancel grace and the "stopped to cancel" wording; orphan behaviour of the real worker. |

If a measurement cannot be taken (no weights, no MPS), the ruling says so and gives the exact command for the owner. Nothing is estimated.

## 6. Sizing and pressure (T5)

- The residency estimate is `ceil(peak_mb × 1.25)` where `peak_mb` is the largest measured peak for the backend at the largest context and horizon (spike 2), kept in `sizing.py` and read by the catalog; no second copy of the 1.25.
- Economy: one slot, unload as soon as nothing is pending, 10 default samples. Elevated halves the sample batch (minimum 1) and keeps one resident model; Critical holds before load and at the next batch boundary. These are the 3A manager rules; 3B adds tests that run them with the measured numbers through fakes.
- Idle-unload timers: 0, 120 s, 600 s, tested per profile with the real catalog numbers.
- Shutdown with a real run active: the manager kills the worker from `request_stop()`; the 4 s budget is tested with a worker that mimics Kronos batch timing and, in the model-marked tests, with the real worker.

## 7. Decisions

| # | Decision |
|---|---|
| **D11** | Task order is T1, M0, T2, T3, T4, T5, T6: the spikes run in the shipped worker environment and their results decide the adapter's batching and timestamp handling. Spike 4's cancel half needs the adapter and runs in T4. |
| **D12** | Context arrives as one Arrow file: `context` is [N,4] OHLC or [N,5] OHLCV (the column count says whether volume is sent), with optional `turnover` [N], `timestamps` [N] int64 epoch ms UTC, `future` [H] int64. The message set is unchanged except `ForecastParams.tz`. |
| **D13** | The adapter calls the official `predict` and `predict_batch` unmodified. It re-implements no sampling, normalisation or tokenisation. |
| **D14** | Real-model tests are marker `model`, spawn the real worker as a subprocess, take weights from a local Hugging Face cache named by `QUANTORA_HF_CACHE` (default `~/.cache/huggingface/hub`) and symlink them into a temporary models folder, and **skip with a message** when the cache or the worker environment is missing. A skipped run is not reported as a pass. |
| **D15** | The forced-MPS-failure test runs the real adapter through a small wrapper script in the tests folder that makes `run` raise an MPS-style error when the backend is `mps`; the manager's fallback path is then exercised against a real process. No test hook is compiled into the production adapter. |
| **D16** | The vendored tree is limited to `model/` and `LICENSE` and is covered by `vendor_tree_sha256`. Upstream bytes are unchanged; this is verified at vendoring time against the pinned commit. |
| **D17** | Every decision made while executing is one `Ruling:` line in the 3B rulings file, with the JSON path for any measurement. |

## 8. Verification and cadence

`make lint test` pristine (ruff, mypy strict, vendored-hash test, architecture tests, the wording scan over every new string, the default suite with the fake worker). `cd engine && uv run pytest -m model -q` with `QUANTORA_HF_CACHE` set and `make setup-models` done. `make e2e` only when port 1420 is free; this addendum's work touches no UI, so a skip is reported, not hidden. Cadence per the handoff: implementer tasks (model `claude-sonnet-5-5-medium`), one final review (`claude-sonnet-5-5-high`, fresh), one fix wave, rulings as decisions are made. Commits are conventional with no assistant attribution. Nothing is pushed; nothing is merged. The owner merges `feat/phase3b-kronos` into local main.

## 9. Risks

- **Torch 2.15 and MPS on this machine** may behave differently from the 3A throwaway venv under a fresh lock; M0 runs on the locked worker environment, so the numbers are the shipped ones.
- **MPS memory is not in `phys_footprint`.** Spike 2 compares it with the driver-allocated figure; if it is invisible, the estimate adds the worker's own reported figure (3A §10).
- **Batching changes the draws.** The gate in spike 3e decides; if it fails, one sample per call.
- **The 16 GB claim** stays budget-argued on an 18 GB machine; the real run is an owner check.
- **Weights in `/tmp`.** The only local copy is a throwaway cache from 3A. If the system cleared it, model tests skip and M0 results already committed remain the record.
