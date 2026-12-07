# Phase 3A rulings

Decisions made while building the model platform (plan `docs/superpowers/plans/2026-12-07-phase3a-models.md`, design `docs/superpowers/specs/2026-12-07-phase3a-models-design.md`).

## Rulings made while writing the plan

- **R1.** Array transport is a temporary Arrow IPC file per array, not `.npy`. The user locked this over design D9. pyarrow is already an engine dependency. The JSON message set is unchanged. Each `files` value ends in `.arrow`. Shape and dtype travel in Arrow schema metadata (`quantora.shape`, `quantora.dtype`). No pickle.
- **R2.** Forecast Lab defaults carried on the request type: 1m, 5m, 15m and 30m use context 256 and horizon 12; 1h and 4h use context 512 and horizon 24; 1D uses context 256 and horizon 20. 1W and 1M stay at the design's 400 and 12, because the user did not restate them. A context above 512 is rejected even when a model spec would allow more.
- **R3.** The install audit detail is `{revision, files: <count>, bytes: <total>}` only. No paths, hashes, queries, or `Location` values. The `model_installs.files` column still stores the JSON map from migration 005.
- **R4.** Spawn `PATH` is exactly `/usr/bin:/bin:/usr/sbin:/sbin`. The thread caps (`OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS`, `NUMEXPR_NUM_THREADS`) equal the profile's `duckdb_threads`. The fake worker reads `<weights_dir>/scenario.json` when that file exists. The spawn environment is built from scratch and never inherited.
- **R5.** `EgressGateway`'s positional `allowlist` stays the provider set used by `request()`. `model_hosts` is keyword-only and is the only set `download()` accepts. `request()` still does not follow redirects.
- **R6.** New `Profile` fields are set on the three profiles. Dataclass defaults equal Economy so existing positional `Profile(...)` calls keep working.
- **R7.** `huggingface.co` may be written into `MODEL_HOSTS` before spike 1. CDN hosts are written only after spike 1 records them.
- **R8.** Provisional until a spike replaces them: `sample_batch` economy 5, balanced 10, performance 25; unload grace 2 s; handshake timeout 60 s; cancel grace 5 s; batch deadline 30 s; residency safety factor 1.25; platform horizon ceiling 120; sample cap 100. These live in `quantora_engine/models/sizing.py` and nowhere else.

## Spike rulings

- Ruling: spike 1 metadata pass — code `shiyu-coder/Kronos` at `67b630e67f6a18c9e9be918d9b4337c960db1e9a`; Kronos-base revision `2b554741eca47781b64468546e77fef3e85130e6` (`model.safetensors` sha256 `abff193acab6db1a0368e9773e75799d11403b6d054ee6d5f0a11aeabc5f4b83`, 409264008 bytes; `config.json` sha256 `77ebc3038b647709b92be002f801d72e1a385f4c8c2c5aa1cc6cf21fcfe44eb2`, 228 bytes); tokenizer revision `0e0117387f39004a9016484a186a908917e22426` (`model.safetensors` sha256 `59d85f6af76a2c3b8240ea06cb21db4213b4eeca053f246b23e29cf832fc6bee`, 15842368 bytes; `config.json` sha256 `2366e7ccfec76cbc19cf3c4c1b9c5d901be336ca1e83f2d2292c9bff381b77a2`, 301 bytes); weight files are `.safetensors` and `.json` only; redirect hosts are exactly `huggingface.co` and `us.aws.cdn.hf.co`; `config.json` redirects relatively and stays on `huggingface.co` — T3 may add `us.aws.cdn.hf.co`. A relative `Location` is resolved against the current URL before the host check. The set is small and exact, not unbounded. A later unknown host fails closed with `network.host_not_allowed`. Machine: Darwin arm64, macOS 27.2.1, Python 3.12.4. Evidence: `engine/bench/results/phase3a/spike1_metadata.json`.
- Ruling: spike 1 cpu pass — throwaway venv, torch 2.15.0, numpy 2.5.5, pandas 2.2.2, Python 3.12.4, `torch.backends.mps.is_built()` true and `is_available()` true; CPU reference context 400 horizon 48 `sample_count` 1 with `torch.manual_seed(7)` finished in two fresh processes, both finite, SHA-256 `c282e0a6397b1311673ed9c859550a29bb62cd7ad3dc4b450554d0a1032b3777` on both; cached load 1.519 s and 1.112 s, forecast 6.374 s and 6.245 s — two draws without that seed were not identical, so a rerun must set the seed. Does not block the platform. Evidence: `engine/bench/results/phase3a/spike1_cpu.json`.
- Ruling: spike 2 partial — not the full grid. Measured `phys_footprint` peak 945473504 bytes on the first CPU process (context 400, horizon 48, sample 1, weight download included) and 643319320 bytes on a warm process (context 512, horizon 12, sample 1). Both times 1.25 are under 3072 MB. Context 512 horizon 120 was not run, so the Economy gate for that cell is not claimed and `sample_batch` stays at R8. A SIGKILL of a throwaway process left the pid gone. Catalog `peak_mb` is 902, from the higher measured footprint. Horizon 120 and MPS timing are not measured.
- Ruling: spike 3 not run — the input contract was not re-measured at the pin — blocks T6's data notes. The platform rules in design section 8 stay. Does not block T1–T5.
- Ruling: spike 4 not run — does not block T1, because the array transport is locked to Arrow IPC by R1.
- Ruling: spike 5 not run — does not block 3A. Chronos-Bolt is not implemented. The provisional alternative remains Chronos-Bolt small for plan 3D.
- Ruling: spike 6 not run — does not block 3A. statsmodels is not added to the engine.

## Rulings made while executing

- Ruling: T4 does not edit `context.py`. Tests build `ModelManager` with fakes. T5 owns wiring, routes, the marker, and docs — the plan allowed both tasks to touch `context.py`, and one writer avoids a merge conflict.
- Ruling: T1 raises `models.worker_protocol` from `models/worker.py` and does not create `models/errors.py`. T3 creates that module and may adopt the code.
