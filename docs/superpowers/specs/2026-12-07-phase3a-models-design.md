# Phase 3A: spikes and the model platform — design

Status: approved by the owner on 2026-12-07. Builds on Phase 1 (binding for everything not restated here) and Phase 2. Spec: `PRODUCT_SPEC.md` §5.2, §5.3, §8.4, §8.5, §11, §13, §14 and Phase 3 in §16. Parents: `docs/MODEL_LIFECYCLE.md` and the Phase 1 design §8 (the seams), `docs/RESOURCE_MANAGEMENT.md`. Where this document and a Phase 1 design section differ, this one wins for Phase 3 (the differences are listed in section 3).

Nothing in this document has been run. No spike, no model download, no worker, no code. Every number marked *provisional* is a starting value that a spike ruling replaces.

## 1. Intent

Give Quantora a safe place to run a forecasting model, before any particular model is wired in. After 3A the engine can install a model's weights through the gateway and verify them, start a model in its own process, run a forecast request in it with a lease, cancel it, unload it so the OS gets every byte back, and describe the result as evidence. It does all of this against a fake model, in CI, without torch. The real Kronos adapter is 3B.

Why a platform first: the hard parts of Phase 3 are not the model call. They are memory on a 16 GB Mac, cancelling a run that is inside a native library, keeping the network closed during inference, and not overclaiming what a sample distribution means. Each of these is easier to get right once, against a fake, than to retrofit around Kronos.

Why spikes first: several facts that shape the platform are unknown today (what Kronos really costs, whether MPS misbehaves, what the model accepts). Section 10 lists them. The design says what changes if each one fails, so a failed spike changes a constant or a lease, not the architecture.

## 2. Scope

Phase 3 split (agreed):

| Plan | Contents |
|---|---|
| **3A** | Spikes, and the model platform: worker protocol and process, catalog and install, manager and state machine, leases and pressure, forecast contract, API and events, migration 005 |
| 3B | Official Kronos adapter (worker side) and the real catalog entry's use end to end |
| 3C | Statistical baselines, forecast storage and history, historical evaluation |
| 3D | Alternative model adapter (Chronos-Bolt small, subject to spike 5) |
| 3E | UI: Forecast Lab, Model dashboard, chart overlay |
| 3F | Benchmarks, docs, final review |

**3A delivers:**
1. The six spikes as milestone M0: procedures, pass and fail gates, scripts, and rulings. The owner runs the ones that download anything.
2. A stdlib-only wire protocol package and a worker runtime (JSON lines over stdio, `.npy` files for arrays).
3. `WorkerProcess` (engine side), a fake worker for tests.
4. The model catalog (pins), the registry, the `model_install` task, and a download path in `net/` that follows redirects only inside the allowlist.
5. `ModelManager`: the state machine, one residency lease per worker, slots and a model memory pool per profile, idle unload, sequential execution, MPS-to-CPU fallback, pressure behaviour.
6. The forecast contract: `ForecastRequest`, `ResolvedRequest`, `ForecastResult`, `ForecastEvidence`, the input rules, the honesty rules. A `forecast_run` task wrapper and a sink interface. No public forecast route.
7. API `/models`, `/models/{id}/install|load|unload`, event `model.state`, migration `005_models.sql`.
8. `-m model` marker, excluded by default.

**Out of scope, named so they are not absorbed:**
- 3B: the Kronos adapter code, the vendored Kronos tree's use, Kronos-specific input mapping. 3A's protocol only has to carry what 3B needs (sections 5 and 8).
- 3C: baselines, forecast tables and history, evaluation, calibration numbers. 3A fixes the storage contract (section 8.6) and nothing else.
- 3D: the Chronos adapter. 3E: every screen. 3F: benchmarks and the final docs pass.
- Deferred entirely: fine-tuning, Kronos-small and Kronos-mini beyond an optional spike, model weighting, indicator ML (XGBoost, LightGBM), Phase 2 leftovers (⌘K indicator commands, the correlation benchmark chooser), the OpenAI orchestrator, any automatic model substitution.

**Non-goals and anti-goals** (a failure even if it technically works):
- The engine importing torch, transformers, huggingface_hub or safetensors.
- A model weight file that was not hash-checked against a pin written in the repo.
- Any network traffic during inference, or any download path that does not go through `EgressGateway`.
- A forecast presented as a calibrated probability, or as certain, or with buy, sell, target or "will" wording.
- Silently substituting a model, truncating the context, dropping flagged bars, or feeding stored zero volume to a model as if it were measured.
- A worker still holding memory after unload.
- A secret in a worker's environment, argv, logs or errors.

## 3. What the code looks like today

These are facts in the repository, found by reading it for this design. Each shapes a decision below.

| # | Fact (where) | Consequence |
|---|---|---|
| 1 | `ResourceManager` has **one pool**: leases are granted when `used + estimate <= profile.engine_budget_mb`, and `_check_budget` fails fast against the same figure (`resources/manager.py`). `Kind` already includes `"model"` but nothing special happens for it. | The model pool is separate (section 7.1). Phase 1 design §3 and spec §14.4 budget "local AI workloads" apart from the "local backend" (3 GB against 1 GB, on a 16 GB Mac). |
| 2 | `_dispatch` counts **every** non-interactive lease against `bg_concurrency` (Economy: 1). | A model lease must be exempt, or one forecast would block every scan and every analysis task, and the reverse. |
| 3 | `Profile` has no model fields (`resources/profiles.py`), although `RESOURCE_MANAGEMENT.md` and Phase 1 design §3 list "model slots / idle unload" and "default forecast samples" as Phase 3 rows. | 3A adds the fields with the table's values. |
| 4 | `EvidenceMeta.kind` is `Literal["calculated"]` (`analysis/evidence.py`). `model_forecast` and `statistical_estimate` exist **only in the documented taxonomy** (`MODEL_LIFECYCLE.md`, Phase 1 design §8), nowhere in code. | 3A defines the shared `EvidenceKind` literal and the first non-analysis evidence block (`ForecastEvidence`). |
| 5 | The gateway never follows redirects (`follow_redirects=False` in `EgressGateway._http`) and `request()` returns the 3xx as is. Allowed hosts are one exact-host set, HTTPS only, port 443 (`net/gateway.py`). A Hugging Face file URL is expected to redirect to a CDN host. | A separate `download()` method in `net/` follows redirects one hop at a time, re-checking mode, scheme and host at every hop. `request()` stays as it is. |
| 6 | `tests/test_no_raw_http.py` fails on any import of httpx, requests, aiohttp or urllib.request outside `net/`. | The downloader lives in `net/`. It also bans `torch`, `transformers`, `huggingface_hub` and `safetensors` under `quantora_engine/` (section 12). |
| 7 | The Makefile runs `pytest -q -m "not live"`. A `-m` on the command line **replaces** the one in `addopts` (`pyproject.toml`: `addopts = '-m "not live"'`). | Adding a `model` marker to `addopts` alone does not exclude it from `make test`. Both places change to `not live and not model`. |
| 8 | Highest applied app migration is `004_scan_runs.sql` (`store/migrations/app/`). | The new file is `005_models.sql`; the plan's "005" is correct. |
| 9 | `__main__.py` exits with `os._exit` after the stores close; the shutdown budget is about 3.85 s worst case, with the shell's SIGTERM at 5 s (`__main__.py` comment, `context.py` `QUEUE_*` constants). `request_stop()` is called as soon as shutdown is asked for, from the control thread. | Workers are killed from `request_stop()` (a signal, microseconds) and only reaped later, so the model part adds at most about 0.1 s. |
| 10 | The control channel is stdin JSON lines (`init`, `secret.update`, `shutdown`), EOF means exit; stdout carries only `READY port=N`; logs go to files (`core/control.py`, `__main__.py`). | The worker channel uses the same discipline (section 5). |
| 11 | Phase 1 §2: `make setup` runs `uv sync --frozen`, and "uv is never invoked at runtime, so the launcher can't resolve or download anything". Spec §3.4 and §13.4: pinned dependencies, safe installation. | Worker environments are created by `make setup-models` in the user's terminal (decision D4), not by the engine. |
| 12 | `read_window` takes a `SeriesRequest` window and caps it at 20,000 bars; `read_latest(n)` reads the newest n; `read_bars(before=, limit=)` pages back from a timestamp (`analysis/service.py`, `data/bars.py`). | Context building for a forecast uses `read_bars(before=as_of+1, limit=n)` plus `flag_page`, in a worker thread. 512 bars is far below the cap. |
| 13 | A missing-volume bar is stored with `volume = 0` and marked only by a `missing_volume` row in `data_issues` (`DATA.md`, 2A design §4.5). Kronos, per its documentation, accepts a frame without `volume` and then fills volume and amount with zeros, and normalises each window by its own mean and standard deviation. | The engine decides whether volume goes to the model, from the flags, and says so in the evidence (section 8.3). Zeros are never passed off as measurements. |
| 14 | The test fixture `_no_resource_leaks` asserts `used_mb == 0` and no active leases for every `ResourceManager` built in a test (`tests/conftest.py`). | It is extended to the model pool, so a residency lease that outlives a test fails it. |
| 15 | `EventBus.publish` must run on the loop thread; the pressure callback `_on_sample` already publishes from the loop (`context.py`). | The manager is asyncio-only (asyncio subprocess, no threads), so `model.state` publishes from the loop with no hop. |
| 16 | The Phase 1 recon machine is an M3 Pro with 18 GB (`HARDWARE.md`); the spec's primary development machine is an M5 Pro with 24 GB. 16 GB is approximated, never measured. | Spike numbers are recorded with the machine. The Economy gate is argued from budgets, and the real 16 GB run stays an owner check in `VERIFICATION.md`. |

Kronos facts used here were read from the project's current documentation through Context7 on 2026-12-07 (`predict(df, x_timestamp, y_timestamp, pred_len, T, top_k, top_p, sample_count, verbose)`; per-call normalisation `(x - mean) / (std + 1e-5)` then clipped; NaN raises `ValueError`; missing `volume` is filled with zeros and `amount` derived; `sample_count` averages; `predict_batch` exists; Chronos-Bolt returns quantiles, not sample paths). They are from the repository head, not from a pinned commit; spike 3 re-checks them at the pin.

## 4. Architecture

```
                 engine process (Python 3.12, no torch)
┌─────────────────────────────────────────────────────────────────────┐
│ api/routes/models.py   /models, /models/{id}/install|load|unload     │
│ models/manager.py      ModelManager: states, residency lease, idle   │
│                        timer, one execution lane, fallback, kill     │
│ models/task.py         forecast_run (thin task over manager.run)     │
│ models/install.py      model_install task (via EgressGateway only)   │
│ models/inputs.py       bars → ModelInput (flags, volume rule, ts)    │
│ models/catalog.py      pins (data) · registry.py status from DB+disk │
│ models/worker.py       WorkerProcess: spawn, handshake, IO, kill     │
│ net/download.py        redirect-safe, hash-streaming download        │
│ resources/             + model pool, slots, pressure rules           │
└───────────┬─────────────────────────────────────────────────────────┘
            │ stdin: JSON lines (init, forecast, cancel, unload)
            │ stdout: JSON lines only (ready, batch, done, error, bye)
            │ stderr: drained into the engine log (redacted)
            │ arrays: .npy files in a 0700 per-run directory
┌───────────▼─────────────────────────────────────────────────────────┐
│ worker process, one per resident model, own venv, own interpreter    │
│ engine/workers/protocol/   stdlib-only wire + runtime (shared)       │
│ engine/workers/<model>/    adapter (torch lives here; 3B, 3D)        │
└─────────────────────────────────────────────────────────────────────┘
```

Units, each with one purpose:

| Unit | Does | Depends on |
|---|---|---|
| `engine/workers/protocol/` | Message types, `PROTOCOL_VERSION`, `.npy` helpers, the worker runtime loop (reader thread, cancel flag, EOF exit, socket guard), the `WorkerAdapter` protocol. Stdlib plus numpy only. | nothing |
| `models/worker.py` | One child process: spawn with a minimal environment, handshake, send, read, classify errors, kill, reap, drain stderr, poll footprint. | protocol |
| `models/manager.py` | Everything about when a model is loaded and used. | worker, registry, `ResourceManager` |
| `models/catalog.py`, `registry.py` | What a model is (pins) and what is installed and ready now (DB plus disk). | store |
| `models/install.py`, `net/download.py` | Getting verified weights onto disk. | gateway, catalog |
| `models/inputs.py` | Turning stored bars into a `ModelInput`, applying the volume and look-ahead rules. | analysis read path |
| `models/task.py` | Running a request under the queue (cancel, pause, pressure, notes). | manager |

**Where 3E attaches later** (named only): a Forecast Lab and a Model dashboard screen under `app/src/screens/` registered in the rail (`app/src/shell/Layout.tsx`, `icons.tsx`); the "Loaded models — available in Phase 3" placeholder in `app/src/screens/SystemMonitor/index.tsx`; a chart overlay in `AssetWorkspace`. They consume `/models`, `model.state`, and 3C's forecast API.

## 5. Worker process and wire protocol

### 5.1 Process rules
- **One model per worker, one worker per model.** Its interpreter is `engine/workers/<id>/.venv/bin/python`, from that model's own `pyproject.toml` and `uv.lock`. The engine never imports torch (enforced by a test, section 12).
- **Spawn.** `asyncio.create_subprocess_exec`, with pipes for stdin, stdout and stderr, `start_new_session=False` (the worker stays in the engine's process group, so the shell's group kill reaches it too).
- **Environment: an allowlist, built from scratch, never inherited.** `PATH` (system only), `LANG`, `TMPDIR` (the run root under `<data>/tmp/models/`), `HOME` (a private folder under the data dir), `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `DO_NOT_TRACK=1`, `PYTORCH_ENABLE_MPS_FALLBACK=0` (so an unsupported MPS op raises and is recorded, instead of quietly running on the CPU while the result says MPS), and the thread caps. No proxy variables, no tokens, no engine secrets. A test spawns a worker with a secret in the store and the parent environment and asserts neither appears in its environment, argv or stderr.
- **No network, three ways.** The environment flags above; the runtime's **socket guard** (it replaces `socket.socket.connect` and `create_connection` so anything but a Unix or loopback address raises and is reported as an error; the fake worker has a test that tries it); and an owner check with `nettop`/`lsof` on the worker while it runs (`VERIFICATION.md`). `sandbox-exec` was considered and not adopted: deprecated, and not something to rely on.
- **No orphans.** The runtime's reader thread treats stdin EOF as "exit now" (`os._exit`), so an engine killed with SIGKILL leaves no worker. Spike 4 measures it.
- **Unload is process exit.** The engine sends `unload`; the worker releases its adapter and exits 0. After a 2 s grace (*provisional*) the engine kills it. A killed worker's memory returns the same way (the kernel reclaims it); spike 2 measures both.
- **Shutdown kills.** `request_stop()` calls `ModelManager.kill_all()`, which sends SIGKILL to each tracked pid under a lock (thread-safe, no awaiting). `stop()` then reaps and releases leases, at most 0.2 s. Weights are read-only, so nothing needs a graceful save. Cancel asks, shutdown kills.
- **stderr** is drained line by line (never left to fill the pipe) into the engine's own logger `quantora_engine.models.worker.<id>`, so the existing redaction filter applies; lines are capped at 2 KB.
- **stdout** carries protocol lines only. A line that is not valid JSON, or longer than 1 MiB, is a protocol error: the worker is killed and the run fails with `models.worker_protocol`.

### 5.2 Messages (protocol version 1)
One JSON object per line, with a `type`. The same style as the shell channel, except that the worker's first line is JSON `ready`, not the text `READY port=N`, because a worker has more to say than a port. Unknown fields are rejected; an unknown `type` is a protocol error.

Engine to worker (stdin):

| type | Fields | Effect |
|---|---|---|
| `init` (first line) | `protocol`, `model_id`, `backend` (`mps`\|`cpu`), `weights_dir`, `run_root`, `threads`, `log_level` | The worker validates, loads the adapter (weights, tokenizer), prints `ready`. |
| `forecast` | `run_id`, `out_dir`, `files` (relative `.npy` names: context, timestamps, future timestamps, and the optional volume and turnover columns), `params` (horizon, samples, sample_batch, seed, sampling dict, channels, quantiles) | Draws the samples in batches. |
| `cancel` | `run_id` | Sets the cancel flag; honoured at the next batch boundary. |
| `unload` | | Free, reply `bye`, exit 0. |

Worker to engine (stdout):

| type | Fields | Meaning |
|---|---|---|
| `ready` | `protocol`, `model_id`, `backend`, `device`, `fallback` (null, or `{from, to, reason_code}`), `versions` (python, torch, adapter), `load_ms`, `footprint_bytes` | Loaded. If the worker itself fell back at load (MPS unavailable), `fallback` says so. |
| `batch` | `run_id`, `index`, `first_sample`, `count`, `file`, `ms` | One batch of samples written as `[count, H, C]` float64, or the quantile array for a quantile model. |
| `done` | `run_id`, `ms_total`, `samples` | All batches sent. |
| `cancelled` | `run_id`, `completed_samples` | Stopped at a boundary on request. |
| `error` | `run_id` or null, `code`, `message` (at most 500 chars, no data), `retryable_on_cpu` | `code` is one of `mps_unsupported_op`, `mps_oom`, `oom`, `bad_input`, `bad_output`, `network_attempt`, `internal`. |
| `bye` | | Exiting after `unload`. |

### 5.3 Arrays
Arrays travel as `.npy` files (`allow_pickle=False` on both sides) inside a per-run directory `<data>/tmp/models/<run_id>/`, mode 0700, created by the engine and removed when the run ends. Startup sweeps stale ones. Context for one request is about 512 bars × 6 columns of float64 (24 KB); a full output of 100 samples × 120 steps × 6 channels is under 600 KB. The engine checks that every path a worker returns resolves **inside** that directory (no traversal) and loads it in `asyncio.to_thread`.

Chosen over Arrow IPC because pyarrow would have to be installed and pinned in every torch environment, with its own version constraints, for payloads this small. Chosen over base64 inside the JSON line because it keeps the line short and the format boring. Spike 4 measures the round trip; if inline turns out simpler at no cost, the ruling may switch (the message set does not change).

### 5.4 What the protocol has to carry for later models (not built in 3A)
- **Two output kinds.** Kronos produces sample paths over several channels (open, high, low, close, volume, turnover). Chronos-Bolt produces quantile forecasts for one series. `batch` carries either; `ready` and the catalog say which (`outputs: "sample_paths" | "quantiles"`). A quantile forecast is never shown as sample paths, and its evidence says so.
- **Channels.** The result names its channels. A univariate model has `["close"]`.
- **Context length.** `max_context` is per model (512 for Kronos; Chronos-Bolt's is larger), enforced by the engine before the worker is bothered.

### 5.5 Cancellation and hangs
Cancel acts **at a sample-batch boundary**: the worker checks its flag between batches. The engine marks the run `cancelling` at once (a task cancel returns immediately), and waits for `cancelled`. If the worker does not acknowledge within the cancel grace (*provisional* max(5 s, 3 × the measured batch time); spike 4 sets it), the engine kills it, discards the run, and the model goes to `installed` with a note that it was stopped to cancel (the next run reloads). A worker silent for longer than `batch deadline` (*provisional* max(30 s, 20 × the median batch time)) is killed and the run fails with `models.worker_timeout`.

### 5.6 What the run does not do
Runs are not resumable across an engine restart. A restart leaves the task `interrupted`, the worker is gone, and the user runs the request again. Samples are cheap compared with the machinery that would resume them, and per-sample seeds (section 8.4) make a rerun reproduce the same draws on the same backend.

## 6. Catalog, install and verify

### 6.1 The pin lives in the repo
`models/catalog.py` holds frozen `ModelSpec` values (data, reviewed in git):

- `id` (for example `kronos-base`), `name`, `family`, `variant`, `licence`, `outputs`, `channels`, `uses_volume`, `max_context`, `min_context`, `max_horizon`.
- `code`: `{repo, commit, vendor_tree_sha256}` for models that need code (official Kronos: `shiyu-coder/Kronos` at one pinned commit, vendored under `engine/workers/kronos/vendor/`, MIT licence file kept; a test hashes the vendored tree against the pin).
- `weights`: a tuple of `WeightFile(repo_id, revision, path, sha256, bytes)`. For Kronos-base: `NeoQuasar/Kronos-base` and `NeoQuasar/Kronos-Tokenizer-base`, each at one pinned revision, each file with its SHA-256.
- `memory`: measured peak `phys_footprint` per backend and sample batch (from spike 2), and the cost model per sample (from spike 3).
- `worker`: module name and the expected environment stamp (below).

A validator at import time refuses a spec with a file that is not `.safetensors` or `.json` (a pickle-based checkpoint can run code when loaded), a missing hash, a non-hex hash, a host not in the model allowlist, or a revision that is not a full commit id. Unofficial Kronos-MLX is excluded, as in spec §5.2; the catalog has no entry for it and a test lists the ids it expects.

The real `kronos-base` values (commit, revisions, hashes, sizes) are **not known until spike 1** has run in the owner's terminal. Until then 3A's tests use a fake spec, and the real entry is a data-only commit at M6 (section 13).

### 6.2 Install is a task, triggered by the user
`POST /models/{id}/install` queues a `model_install` task (priority background, a small `io` lease, deduplicated per model like a scan). It is the **only** way a download starts: a test asserts that no other code path submits it (no launch-time, no background, no automatic install). Behaviour:

1. Files already on disk and matching their pin are accepted without any network (so manual placement works and works offline). Anything missing needs the network.
2. If something is missing and the mode is `offline`, the request is refused before queueing with 409 `network.blocked`, hint "Switch to Sync in Settings to download, or place the files in `<path>` and install again." In `sync` and `hybrid` it proceeds.
3. Disk space is checked first (twice the missing bytes), with a plain error.
4. For each missing file: `EgressGateway.download(...)` (6.3) streams to `<data>/models/.partial/`, hashing as it goes; the finished file is verified against the pin, then moved into `<data>/models/<id>/<revision>/` (same volume, atomic). The task checkpoints after each file and reports byte progress.
5. When every file verifies, one transaction writes the `model_installs` row and an audit row (kind `models`, action `install`, target = model id, detail `{revision, files, bytes}`: counts only).
6. Going offline mid-download aborts it (the gateway's `cancel_all`); the task becomes `interrupted` with the note, resumable, the partial file kept for a Range resume. A cancel deletes the partial. A hash mismatch deletes the file, fails the task with `models.checksum_mismatch`, and never marks the model installed.
7. `load` re-verifies each file's SHA-256 before the worker starts (about 0.3 s for 400 MB, *provisional*, spike 2 measures it), in `asyncio.to_thread`. That is the integrity check at the point of use. There is no separate verify endpoint.

### 6.3 The download path and the allowlist
- `EgressGateway.download(url, dest, *, expected_sha256, expected_bytes, provider, on_progress)` lives in `net/download.py` and uses the gateway's own client.
- **Allowlist.** Two exact-host sets, `PROVIDER_HOSTS` (today's five) and `MODEL_HOSTS`; `EGRESS_ALLOWLIST` stays as their union. `request()` accepts provider hosts only, `download()` accepts model hosts only (a test fails if either crosses). **Exact hosts, no wildcards** (the rule in CLAUDE.md). `huggingface.co` is certain; the CDN hosts a resolve URL redirects to are **observed, not assumed**, in spike 1's metadata probe (the redirect chain of the pinned files, hosts only, no bytes) and recorded in a ruling. Names recalled from memory (`cdn-lfs.huggingface.co`, `cas-bridge.xethub.hf.co`, and similar) are unverified and are not written into the code until observed. If a host later changes, install fails loudly with `network.host_not_allowed` and the fix is a reviewed edit, never a pattern.
- **Per hop.** HTTPS only, port 443, no userinfo, mode checked, host in `MODEL_HOSTS`. At most 5 redirects; a hop to any other host is refused, audited as `egress_blocked`, and the download stops. No `Authorization` header is ever sent (public repositories, no token), so nothing can leak across hosts.
- **Audit.** Each hop is audited like a gateway request: kind `egress`, host, path (never the query: CDN URLs carry signed query strings), provider `huggingface`, ms, status, plus `bytes` and `hop`. Redirect `Location` values are never stored. Refusals are `egress_blocked`.
- **Resume.** `Range: bytes=N-` from the partial file; a `206` with a matching `Content-Range` continues, anything else restarts. The file is hashed once more after completion (cheap).
- Inference never touches the network (5.1). The only model-related traffic is this download, and `tests/test_no_raw_http.py` stays green because it lives in `net/`.

### 6.4 Worker environments (decision D4)
`make setup-models` runs `uv sync --frozen` inside `engine/workers/<id>/`, in the user's terminal, from a committed `uv.lock` with hashes. It is explicit and outside the app, like `make setup`. It does use the network through uv, not through the gateway, and offline mode cannot govern it; that is recorded in `KNOWN_LIMITATIONS.md`. It writes a stamp (`.venv/.quantora-lock-sha`, the SHA-256 of `uv.lock`); the registry calls the environment **ready** only if the interpreter exists and the stamp matches the lock. `not_installed` therefore reports what is missing: `environment`, `weights`, or both, with the exact command for the first. Installing into a packaged app is Phase 8's problem and is not solved here.

## 7. The model manager

### 7.1 Resources
`Profile` gains (values from spec §14.3 and §14.4; slots take the upper end of each range):

| | Economy | Balanced | Performance |
|---|---|---|---|
| `model_budget_mb` (spec §14.4 "local AI workloads") | 3072 | 4096 | 6144 |
| `model_slots` (resident workers at once) | 1 | 2 | 3 |
| `model_idle_unload_s` | 0 (as soon as nothing is pending) | 120 | 600 |
| `default_samples` | 10 | 20 | 50 |
| `sample_batch` (default and maximum per request) | 5 *provisional* | 10 *provisional* | 25 *provisional* |

`ResourceManager` changes (`resources/manager.py`):
- A `kind="model"` estimate is checked and granted against `model_budget_mb` (its own `used`), never `engine_budget_mb`, with its own plain over-budget message. Head-of-line blocking is per pool, so a blocked model waiter does not stall the engine pool.
- Model leases are **not counted** against `bg_concurrency`. They are never interactive (asserted): pressure always applies.
- The slot cap is `model_slots`, reduced to 1 under Elevated and to 0 under Critical (no new model lease at Critical: "hold before load").
- `snapshot()` adds `model_used_mb`, `model_budget_mb`, `model_slots`; the leak fixture checks them.

**One residency lease per worker.** When a model is loaded, the manager takes a `model` lease and holds it from `loading` until the worker has exited. Its estimate is `ceil(peak_mb(backend, profile.sample_batch) × 1.25)` (the safety factor is *provisional*; the peak is the spike 2 measurement at the largest context and horizon the model accepts), so what a resident worker occupies is always counted, including while it idles in the warm window. A run uses the resident worker and takes no second model lease. `ForecastModel.estimate()` returns this figure; a request that would need more than the lease covers (batch above the profile's `sample_batch`) is refused up front with a plain 422.

This departs from "one lease per run". The 2F lesson (one lease for the whole task; read `lease.batch_rows` before each batch; take a note back when nothing was reduced) is kept for the **run**, which is a task with its own small background `io` lease (like the scan's 32 MB one): before each sample batch the handler sizes the batch as `max(1, sample_batch × lease.batch_rows // profile.batch_rows)`, and at the end drops the lease's generic "batches halved" note unless some batch really ran reduced. Reason for the split: with idle-warm models (Balanced and Performance) a lease that is released at the end of a run and re-taken for residency has a gap in which other leases can take the memory.

**Execution is sequential: one model runs at a time**, in every profile (spec §14.2, §14.6). The slots are for residency (a warm second model avoids a reload); concurrent execution on one GPU is deferred. A single FIFO lane serialises runs across models.

### 7.2 States
Spec §8.5's eight states. `queued` is not on the lifecycle diagram in `MODEL_LIFECYCLE.md`; here it means "installed, a request is waiting for a slot, the pool, the lane or a pressure hold".

```
not_installed ──install──▶ installed ──request──▶ queued ──granted──▶ loading ──ready──▶ ready ⇄ running
      ▲                       ▲  ▲                  │                    │                  │
      │                       │  └──request cancelled┘                   │ any failure      │ idle timer, API,
      │                       │                                          ▼                  │ pressure, eviction
      │                       └──────────process gone, lease released── unloading ◀─────────┘
      └──── files removed ───────────────────────────────  failed (from any state; process dead, lease released)
```

| Transition | Trigger |
|---|---|
| `not_installed → installed` | `model_install` verified every file, or existing files verified. |
| `installed → queued` | A load or run is requested and a slot, pool memory, the lane, or a pressure hold is not available. |
| `queued → loading` | Granted. The manager takes the residency lease, builds the environment, spawns the worker. |
| `loading → ready` | The worker's `ready`. Handshake timeout *provisional* 60 s. |
| `ready → running` | The lane reaches a run for this model. |
| `running → ready` | Done, cancelled, or failed with a run-level error. |
| `ready → unloading` | Idle timer, `POST /unload`, Elevated or Critical pressure, a profile change that lowers slots, or eviction to make room for another model. |
| `running → unloading` | Only with `force`: the run is cancelled, then the worker killed. |
| `unloading → installed` | The worker exited and was reaped, the lease released. |
| any `→ failed` | Spawn error, handshake timeout, crash, protocol error, batch deadline, checksum mismatch at load. The worker is killed and the lease released **before** the state changes. `failed` carries `error {code, message, hint}`; the next `load` clears it. |

`failed` is not stored. After a restart the state is rebuilt from the database and the disk (`installed` or `not_installed`); the last error text is kept in `model_backend_stats` for display only. Pending runs when a worker crashes are failed with the same error rather than retried in a loop.

### 7.3 Idle unload and sequencing
The timer (`call_later`, loop only) starts when a model has no pending or running request and is cancelled by a new one. Economy's `0` means unload as soon as that is true, so a batch of requests for the same model, already submitted, does not reload between them. Balanced and Performance keep the worker warm for 120 s and 600 s. Needing a slot, the manager unloads the least recently used **idle** model, then loads the requested one: this is sequential multi-model execution (spec §14.6). A profile change (`apply_profile`) re-evaluates timers and slots; resident models above the new slot count are unloaded when idle, never mid-run.

### 7.4 Pressure
| State | Idle workers | Load | Run |
|---|---|---|---|
| Normal | Profile timer | Allowed if slot and pool memory | Full `sample_batch` |
| Elevated | Unloaded at once | One resident model at most | `sample_batch` halved (min 1), read from the task lease before every batch |
| Critical | Unloaded at once | Not started: the request waits as `queued` | Holds at the next batch boundary; resumes when pressure eases |

Notes are recorded only when something was actually reduced or held ("sample batches reduced under memory pressure", "held for Ns due to memory pressure"), as in 2F. A held run keeps its model in memory (a held worker cannot be shrunk); that is recorded in `KNOWN_LIMITATIONS.md`. Pressure always overrides the profile, as everywhere else.

### 7.5 MPS to CPU fallback
`backend: "auto"` means MPS preferred, CPU as fallback; `"cpu"` never touches MPS. Fallback is recorded in the result, always, and happens at **whole-run granularity**:
- MPS unavailable, or the load fails with a retryable error: load on CPU. Recorded as `{from: "mps", to: "cpu", reason_code, after_samples: 0}`.
- A run fails with `retryable_on_cpu` (`mps_unsupported_op`, `mps_oom`): the partial samples are **discarded**, the worker is replaced by a CPU one, and the run restarts from sample 0, so one distribution never mixes backends. Recorded with `after_samples = k`.
- After a fallback for a model, later loads in the same engine session start on CPU (so a repeated failure is not repeated); the result still says why. A restart tries MPS again.

### 7.6 No substitution
The request names one exact `model_id`. There is no substitution logic in 3A. The result carries `requested_id` and `used_id` (always equal now) so a future user-permitted swap has a place to be disclosed, and a test asserts equality.

## 8. The forecast contract

### 8.1 Types
Engine side, pydantic, `extra="forbid"`, `Literal` unions (so the generated app types stay precise).

`ForecastRequest`:

| Field | Meaning |
|---|---|
| `model_id` | Exact id. |
| `instrument_id`, `tf`, `source` (default: the dataset's primary), `adjust` (default `split`), `sessions` (default from settings) | The dataset, as everywhere else. |
| `as_of` | Open time (epoch ms) of the last context bar, or null for the latest stored bar. |
| `context_bars` | Between the model's `min_context` and `max_context`. Outside that range is refused with a plain error; the engine never truncates. |
| `horizon` | 1 to the model's `max_horizon`. |
| `samples` | Default from the profile; 1 to 100 (*provisional* cap). |
| `sample_batch` | Default and maximum from the profile. |
| `sampling` | `{temperature, top_p, top_k}`, validated by the model's spec. |
| `seed` | Null means the engine draws one and records it. |
| `volume` | `auto` or `omit` (8.3). |
| `backend` | `auto` or `cpu`. |
| `quantiles` | Levels, for quantile models only. |

`ResolvedRequest` is the request with every default filled in (profile name, seed, source, `as_of`, sample batch), and is what is stored. `ModelInput` is what goes to a worker: `ts_context` (int64), `ohlcv` (float64, N×5), `turnover` (float64 or null), `flags` (uint8), `ts_future` (int64), `volume_used`, the market's timezone name, and the context hash.

### 8.2 Context rules
- **No look-ahead.** The context is the `context_bars` bars with `ts <= as_of`, read with `read_bars(before=as_of + 1, limit=context_bars)`. Bars after `as_of` are never read. A test changes every later bar and asserts the context hash and the result are unchanged (spec §8.4: actual future data stays hidden). Limitation, documented for 3C: stored bars are as revised today, so a historical forecast cannot see the information that existed then (spec §11.7).
- **Flag, never fix.** Flagged bars (gap, missing volume, outlier, OHLC-invalid, revised) go to the model as stored and are counted by kind in the evidence. The only refusals are: fewer than `min_context` bars, a non-finite value, context above `max_context`, a horizon the calendar cannot cover.
- **Future timestamps** are the next `horizon` bar opens after the last context bar: crypto by `bar_end_ms` (month-aware), equities by `SessionCalendar` (regular sessions, early closes, holidays; derived 1h and 4h anchored at 09:30; 1D at 00:00 New York of the session date). Built in `asyncio.to_thread`, as the calendar can block for about 1 s.
- **Prices** are read adjusted (`split`) by default; the evidence records `adjust`. A later split rescales a stored forecast's basis, so the evidence also records the context hash of the exact arrays sent.
- Everything above runs in `asyncio.to_thread`.

### 8.3 Volume
- **The engine decides.** With `volume: "auto"`, volume (and turnover where measured) goes to the model only if **every bar of the context has a measured volume** (none flagged `missing_volume`). Otherwise the volume column is omitted. `omit` forces omission. The stored zero of a missing-volume bar is never sent as a value.
- **What omission means is disclosed.** A model such as Kronos then substitutes zeros for volume itself. The evidence says `volume.used = false`, the reason, the number of missing bars, and that any forecast volume for this run is not meaningful. When volume is used, the evidence carries the dataset's `volume_scope` (`single_venue` for Binance, `consolidated` for Alpaca SIP; equity 1D volume includes extended hours, derived 1h and 4h are regular-session only) and states that forecast volume is a model output in that scope.
- **Turnover.** Measured for crypto (quote volume); for equities there is none, and the evidence says whether the model derived one (`derived_by_model`, from volume and mean price) or none was used. 3B states which.
- Spike 3 measures how much omitting volume moves the price samples; the result goes to `docs/DATA.md` as a data-semantics note.

### 8.4 Samples and reproducibility
- A distribution is built from **single-sample draws**, because a model's own `sample_count` averages (Kronos), which would collapse the distribution. Draws are made in batches of up to `sample_batch` rows (spike 3 decides whether batching is valid, section 10).
- Per-sample seeds are derived deterministically from the run seed and the sample index, so a rerun on the same backend and torch version reproduces the draws. CPU and MPS are not bit-identical; spike 1 and 2 record how far apart they are, and the evidence records the backend and versions.
- The stored configuration (`ResolvedRequest`, code commit, weights hashes, versions) is enough to reproduce a run (spec §5.2).

### 8.5 Result and evidence
`ForecastResult`: `run_id`; `request` (`ResolvedRequest`); `model {requested_id, used_id, name, variant, revision, weights_sha256, code_commit, licence}`; `backend {requested, used, device, fallback}`; `channels`; `distribution {kind: "sample_paths" | "quantiles", n | levels}` and its array; `ts_future`; `evidence`; `timings {load_ms (null when warm), forecast_ms, per_batch_ms}`; `resources {peak_footprint_mb, sample_batches_used, pressure_seen, notes}`.

`ForecastEvidence` is the first non-analysis evidence block, defined next to a shared `EvidenceKind = Literal["observed", "calculated", "historical_observation", "model_forecast", "statistical_estimate", "ai_interpretation", "assumption"]` in `core/evidence.py`. `analysis.evidence.EvidenceMeta` is unchanged. Fields:

- `kind: "model_forecast"`, `engine_version`, `schema_version`.
- `dataset`: instrument id, timeframe, source, adjust, sessions, `volume_scope`, `derived_from`.
- `context`: `as_of`, first and last bar, `context_bars`, `context_hash` (SHA-256 of the exact arrays), flagged-bar counts by kind, `provisional` (history walk pending, as in 2A).
- `model`, `backend` (with fallback), `sampling`, `seed`.
- `volume` and `turnover` blocks (8.3).
- `output_quality`: non-finite values reject the run (`models.bad_output`); OHLC-invalid output bars and negative volumes are **counted and flagged, not repaired**, like input data.
- `calibration`: `{calibrated: false, evaluation_id: null, statement}`. `calibrated` can only be true with an `evaluation_id` that 3C's stored evaluation provides; a test enforces the invariant.
- `caveats`: fixed sentences, for example "These are possible paths sampled from a model. They are not calibrated probabilities unless an evaluation says so, and they say nothing certain about what follows." and "Agreement between models is not evidence that either is right."

**Wording rule, tested:** every string the engine can emit for a forecast (caveats, notes, error messages, status text) is scanned for buy, sell, target, signal, recommend, guarantee, "will" and "going to". The platform never ranks, blends or averages models, and never reports a single "forecast" number without its distribution.

### 8.6 Storage contract for 3C (not built in 3A)
3A fixes what a stored forecast must hold, and builds no table for it. One forecast row: id, created_at, the `ResolvedRequest` JSON, model identity (id, revision, weights hash, code commit), backend and fallback, the evidence JSON, timings and resources JSON, the array as float32 `[N, H, C]` (or quantiles) with its shape, channels and a checksum, and `ts_future`. Actual outcomes are joined later from stored bars by `(instrument_id, tf, source, ts_future)`, never copied into the row. The `ForecastSink` interface (`async save(result) -> id`) is the boundary: 3A ships an in-memory sink used by tests, 3C ships the persistent one and the routes.

## 9. API, events, migration

Strict JSON bodies, `{code, message, hint}` errors, token and Host checks as everywhere. OpenAPI regenerated (`make typegen`, freshness stays green).

- `GET /models` → `{models: [ModelStatus], pool: {slots, resident, used_mb, budget_mb}}`. `ModelStatus`: id, name, family, variant, licence, revision, `state`, `installed`, `environment_ready`, `missing` (list), `bytes`, `outputs`, `channels`, `uses_volume`, `max_context`, `max_horizon`, `backend` (used) and `backend_requested`, `pending_runs`, `last_used_at`, `last_peak_mb`, `last_load_ms`, `idle_unload_s`, `error`, `install_task_id`.
- `POST /models/{id}/install` → 202 `{task_id, reused}`. 409 `network.blocked` when files are missing and the mode is `offline`. A second request for the same model returns the active task.
- `POST /models/{id}/load` body `{backend: "auto" | "cpu"}` → 202 with the current `ModelStatus` (`queued` or `loading`); progress arrives as `model.state`. Errors: `models.unknown` (404), `models.not_installed`, `models.env_missing`, `models.no_worker` (the catalog entry has no runner yet; true for Kronos until 3B), `resources.over_budget` (422).
- `POST /models/{id}/unload` body `{force: false}` → 200 `ModelStatus`. 409 `models.busy` while running unless `force` (cancels the run, kills the worker).
- WS event `model.state {id, state, backend, pending_runs, idle_unload_at, error, revision}`, published on the loop at every transition, not coalesced (transitions are rare). Install progress rides `task.progress`; run progress rides the run task's.
- Settings: no new setting. `update_settings`, `apply_profile` and `set_network_mode` stay the only paths for their state. `apply_profile` calls `models.on_profile`; the pressure callback calls `models.on_pressure`; going offline needs nothing from the manager (loaded models keep working, spec §13.1), the gateway's `cancel_all` already ends a download.
- Errors (new codes): `models.unknown`, `models.not_installed`, `models.env_missing`, `models.no_worker`, `models.busy`, `models.checksum_mismatch`, `models.load_failed`, `models.worker_crashed`, `models.worker_timeout`, `models.worker_protocol`, `models.bad_output`, `models.not_enough_disk`, `models.not_enough_bars`, `models.context_too_long`, `models.horizon_beyond_calendar`.

**Migration `005_models.sql`** (new file; applied ones are never edited; a `*.pre-v5.bak` is taken first):

```sql
CREATE TABLE model_installs (
    model_id TEXT PRIMARY KEY,
    revision TEXT NOT NULL,          -- the pinned revision actually installed
    files TEXT NOT NULL,             -- JSON {relative path: {sha256, bytes}}
    bytes INTEGER NOT NULL,
    installed_at INTEGER NOT NULL,   -- epoch ms
    verified_at INTEGER NOT NULL     -- last full hash check (install or load)
);
CREATE TABLE model_backend_stats (
    model_id TEXT NOT NULL,
    backend TEXT NOT NULL,           -- mps | cpu
    runs INTEGER NOT NULL DEFAULT 0,
    last_load_ms INTEGER,
    last_peak_mb INTEGER,
    last_used_at INTEGER,
    last_error TEXT,                 -- JSON {code, message, hint}, display only
    PRIMARY KEY (model_id, backend)
);
```
Transient states are never stored. One revision per model is installed at a time; a pin bump is a reinstall, and the old files are removed after the new ones verify.

## 10. Spikes (milestone M0)

**Ground rules.** The scripts are written by an implementer in `engine/bench/phase3a/`. Anything that downloads (a venv install from PyPI, the Kronos repository, weights) runs **in the owner's terminal, or after an explicit later go-ahead for the agent**; this design authorises neither. Throwaway venvs live under a temporary folder outside the repository and the data folder; Hugging Face caches (`HF_HOME`) are pointed there too. The harness runs in the engine's environment and **measures the spike process from outside** (`phys_footprint(pid)` polled every 50 ms, plus the spike's own report), as production will. The scripts use a temporary data dir only: never `~/Library/Application Support/Quantora/`, never an Alpaca key. Spike downloads use the libraries' own tooling, outside the app, because they are a developer experiment, not product behaviour. Each result is recorded as a `Ruling:` line in `docs/superpowers/rulings/2026-12-07-phase3a-rulings.md` and as JSON in `engine/bench/results/phase3a/`, with machine, macOS, torch and commit. Fixtures are synthetic seeded OHLCV (committed, no licensing question). The machine is the owner's (an M3 Pro, 18 GB per `HARDWARE.md`), so 16 GB is argued from budgets, as in 2F.

| # | Question and procedure | Pass | If it fails |
|---|---|---|---|
| **1** | **Install and CPU reference.** (a) *Metadata only, no weights:* for both Kronos repositories and the code repository, record the full commit, the file list, sizes, SHA-256 of each LFS file, and the redirect chain **hosts** of a resolve URL. (b) In a throwaway Python 3.12 arm64 venv, install the vendored official Kronos at that commit with torch and the other pins from a hash-checked lock. Record Python, torch, pandas, numpy versions, `torch.backends.mps.is_built()` and `is_available()`. (c) Run a CPU reference forecast on a fixture window (context 400, horizon 48, one sample, fixed seed), twice, in fresh processes. | Installs from the pinned lock without compiling from source; the run completes; two CPU runs are bit-identical; outputs are finite; the weight files are `.safetensors` and `.json` only; the redirect hosts are a small, exact, observable set. | Pins do not resolve on 3.12: ruling picks another Python minor for that worker only (the engine stays on 3.12), or loosens a transitive pin while the official code stays unmodified and disclosed. If official Kronos cannot run at all, Phase 3 re-plans with the alternative model first, by the owner's decision. Non-safetensors weights: refuse in 3A and ask. Redirect hosts unbounded: stop and ask. |
| **2** | **Memory and time.** Kronos-base, MPS and CPU, grid: context {128, 512} × horizon {1, 48, 120} × sample batch {1, 4, 8}. Record import time, weights load time, first run (shader compile) and steady run, baseline footprint after load, **peak** `phys_footprint`, memory after process exit (pid gone; footprint and `vm_stat` free pages back within 10% of the pre-spawn value within 5 s), for both a clean `unload` and a SIGKILL. Cross-check that MPS allocations show up in `phys_footprint`: compare against `torch.mps.current_allocated_memory()` and the system-level `vm_stat` delta. Time SHA-256 of the weights. | Economy gate: peak × 1.25 ≤ 3,072 MB at context 512, horizon 120 and Economy's `sample_batch`, on the backend Economy will use. Memory returned after exit on both paths. `phys_footprint` accounts for MPS to within 25% of the system-level delta (otherwise the lease underestimates). | Peak too high: batch cap lowered (a smaller `sample_batch`), then CPU-only on Economy, then "Kronos-base is Balanced and up; Economy is not supported in Phase 3" with the optional Kronos-small spike as the owner's explicit choice (never silent: spec §5.2). Memory not returned: the worker restarts per run instead of idling warm. Footprint blind to MPS: the estimate adds the driver-allocated figure from the worker's own report. |
| **3** | **Input contract.** Read the model code at the pin and test. (a) What happens at 513 context bars (reject or truncate); the engine rejects either way. (b) Normalisation and clipping, and what a flat window does. (c) Timestamps: strictly increasing; exchange-local wall clock versus UTC for equities (does the DST shift change forecasts); gaps. (d) Volume: price samples with real volume, zero volume, and omitted volume; the `amount` derivation. (e) `sample_count` averaging confirmed; whether a batch of duplicated series gives independent draws equal in distribution to a loop of single samples (two-sample comparison of close at the horizon, 50 draws each, as a sanity check, not a proof). (f) Seed behaviour. (g) Cost per sample at horizons 1, 12, 48, 120 (context 400 and 512, both backends) and a fitted `t = a + b·H`. (h) OHLC-invalid output bars. | Every fact above is written as a ruling table; each engine rule in section 8 is implementable; (e) shows no gross difference between batching and looping. | Batching not independent: `sample_batch` is fixed at 1 everywhere, the Elevated lever on batch size disappears, and pressure acts through holds, slots and unloading only; samples are never silently reduced. Local-time versus UTC matters: `ModelInput.tz` and the adapter use the winner (3B). Output often OHLC-invalid: the flag counts stay; a repair is not added. |
| **4** | **Protocol and cancellation.** With the fake worker first: round-trip latency of 1,000 messages (p50, p99), the largest array round trip as `.npy` versus inline, spawn-to-ready, orphan check (SIGKILL the engine, worker gone within 2 s), engine `stop()` with a worker mid-batch finishing within 4 s of `request_stop()` with the pid dead. Then with real Kronos once spikes 1 and 2 are done: cancel acknowledgement latency at horizons 1, 48, 120, requested at random moments. | Protocol overhead p99 ≤ 10 ms per message and ≤ 2% of a batch; cancel acknowledged within one batch time plus 250 ms, or the kill path completes inside the grace; shutdown within the 4 s budget, no orphan. | Overhead high: switch arrays inline. Batches too long to cancel responsively: kill-after-grace becomes the stated cancel behaviour and the UI says the model reloads next time. Step-level cancel would need changing official Kronos, which is not allowed. |
| **5** | **Alternative model.** Chronos-Bolt small against the current official TimesFM, each in its own throwaway venv from a pinned lock: licence of code **and** weights read from the pinned repositories (not from memory), parameter count, weights size, peak footprint on CPU and MPS (if either runs), load time, latency at context 512 and horizon 12, 48, 120, output form, volume support, install pins and conflicts, last release and activity date. | Chronos-Bolt small passes if: permissive licence, official and maintained, works on CPU, peak footprint ≤ 1 GB and latency ≤ 5 s on CPU at context 512, horizon 48 (*thresholds provisional, my call*). It is the default. TimesFM replaces it only if it **beats** Chronos on memory **and** latency **and** has a clean licence and a working CPU or MPS path. | Both fail: 3D is reconsidered by the owner. 3A is unaffected (the platform is model-agnostic; the fake worker proves it). Note: Chronos-Bolt gives quantiles of one series, so it cannot show candle paths or volume; the Lab labels that. |
| **6** | **statsmodels or numpy.** For each baseline 3C needs (last value, random walk with drift, moving average, seasonal naive, ETS, ARIMA with fixed orders), write a numpy reference in a throwaway script and compare with statsmodels on fixture windows; record numeric agreement, fit time, memory, and the dependency weight (statsmodels brings scipy and patsy). | numpy is enough if every needed baseline agrees with statsmodels to 1e-6 (deterministic ones) or an agreed tolerance (fitted ones) in under about 150 lines each, or the set can omit fitted ARIMA and ETS by the owner's choice. | A required fitted baseline cannot be matched: the ruling adds statsmodels to **3C's** plan (engine dependency, `DEPENDENCIES.md`, memory measured), not 3A's. 3A changes nothing either way. |

**Order and dependencies.** 1 first (it fixes pins and hosts), then 2 and 3, then 4 (its real half needs 1 and 2), 5 and 6 independently. Spike 5 and 6 can run in parallel with the platform build. Platform milestones M1 to M5 use only the fake worker and do not wait for spike results; M6 (real pins and sizing constants) does.

**Optional spike 7 (named, not planned):** official Kronos-small or Kronos-mini memory and speed, only if the Economy gate in spike 2 fails or the owner asks. Never substituted automatically.

## 11. Decisions

The owner can overturn any of these on review. D1 to D3 are the three open questions from the scope document, recorded with the recommended defaults; D4 onwards are calls made while designing.

| # | Decision | Default recorded | If overturned |
|---|---|---|---|
| **D1** | First alternative model | **Chronos-Bolt small** (Apache-2.0), provisional until spike 5; TimesFM only if spike 5 shows it wins on memory and latency with a clean licence. | 3D adapts to the other model; 3A needs no change. |
| **D2** | Model download from the app | **Allowed:** user-initiated only (the install button; never at launch, never in the background), `sync` and `hybrid` only, refused in `offline` with the manual-placement hint. Existing verified files install without any network. | Install becomes a manual-placement-only flow (`POST /install` just verifies files already on disk); the downloader and the Hugging Face hosts leave the allowlist. |
| **D3** | Forecast Lab (3E) defaults | See the table below. They are **3E defaults**; 3A's request type only has to express them. | 3E changes its defaults; the platform's limits (`max_context`, `max_horizon`) come from the model spec and spike 3, not from the Lab. |
| **D4** | Worker environments are made by `make setup-models` (uv, in the user's terminal), not by the app. | As described in 6.4. | In-app environment install through the gateway would need PyPI hosts on the allowlist and wheel-hash verification: more scope, more attack surface, and a new network path; not recommended for 3A. |
| **D5** | A separate model memory pool (`model_budget_mb`, spec §14.4) and slots outside `bg_concurrency`. | 7.1. | One shared pool would make a 2 GB worker consume most of Economy's 2.5 GB engine budget and block scans. |
| **D6** | One residency lease per worker, plus a small task lease per run. | 7.1. | One lease per run leaves idle-warm models (Balanced, Performance) outside the accounting. |
| **D7** | Whole-run MPS-to-CPU fallback, sticky for the engine session. | 7.5. | Per-sample fallback would mix backends in one distribution. |
| **D8** | Execution is one model at a time in every profile; slots only keep models warm. | 7.1. | Concurrent execution on Performance is a later ruling after the benchmarks. |
| **D9** | Arrays as `.npy` files; JSON-typed `ready` handshake. | 5.2, 5.3. | Inline base64 or Arrow IPC change the transport only, not the message set. |
| **D10** | No public forecast route in 3A; `forecast_run` and `ForecastSink` exist so the platform is testable end to end. | 8.6. | A thin `POST /models/{id}/forecast` could be added now at the cost of exposing an unstored result. |

**D3: Forecast Lab defaults (3E).** Grounded in Kronos's 512-bar limit and the 400-bar lookback of its own example, and in the spike 3 cost grid (horizons 1, 12, 48, 120). Spec §8.4 asks for configurable context, horizon and samples; these are only the starting values.

| Timeframe | Context bars | Horizon bars | Reading of the horizon (24/7 markets; an equity bar count spans fewer clock hours) |
|---|---|---|---|
| 1m, 5m, 15m, 30m | 400 | 48 | 48 minutes, 4 hours, 12 hours, 24 hours |
| 1h, 4h | 400 | 48 | 2 days, 8 days |
| 1D | 400 | 12 | 12 sessions (about 2.5 weeks of equity sessions) |
| 1W | 400 | 12 | 12 weeks |
| 1M | 400 | 12 | 12 months |

- Samples default to the profile's (10, 20, 50); the Lab may lower or raise them up to 100.
- The context ceiling is 512 and the horizon ceiling 120 (*provisional* until spike 3). A dataset with fewer than the default context bars (a monthly series of a few years) is shown as such in the Lab, "Only N bars are available", and the user's Run is what sets the context to N: never silently, and never the engine's choice. The request type refuses a count it cannot supply (`models.not_enough_bars`).
- Nothing here claims a horizon is meaningful for any instrument. The Lab shows the horizon in time as well as in bars, because a bar count means different things on different timeframes.

## 12. Verification and tests

**Verification expectations** (stated now, run later): `make lint test` pristine (ruff, `mypy --strict` on `quantora_engine`, app lint, no warnings); fake-worker tests cover the whole platform with no torch present; `-m model` is excluded by default; `tests/test_no_raw_http.py` is green; the audit log shows only allowlisted download hosts and counts-only rows. Real-model checks are owner-run, listed in `docs/VERIFICATION.md`.

**Marker.** `model` is added to `markers` and to `addopts` in `pyproject.toml` as `-m "not live and not model"`, and the Makefile's `test` target changes the same way (fact 7). `uv run pytest -m model -q` runs the real-Kronos tests later (3B onward): they need the environment and weights, make no network call, and are run by the owner.

**Tests** (real SQLite and DuckDB in tmp dirs, `respx` for HTTP, a fake worker for everything else):
- *Protocol:* message validation both ways, unknown type and field rejected, oversize line, non-JSON stdout, versions mismatch, `.npy` path traversal refused, `allow_pickle` never used.
- *Worker process:* handshake, minimal environment (no secret, no token, no proxy variable, only the allowlist), stderr drained and redacted, EOF exit, kill and reap, orphan check, socket guard refuses a connect.
- *Fake worker:* deterministic seeded samples; configurable delay per batch, crash at batch k, `mps_unsupported_op` when the backend is `mps`, hang, ignore cancel, non-finite output, giant line, a network attempt, a path outside the run dir.
- *Manager:* every transition in 7.2; `queued` while a slot, pool or lane is taken; sequential multi-model execution (A runs, B queues, A unloads, B loads); idle timer for the three profiles (fake clock); Economy unloads immediately but not between already-submitted requests for the same model; eviction of the LRU idle model; profile change lowering slots; `failed` clears on load; pending runs fail with the crash error, no retry loop.
- *Resources:* model pool separate from the engine pool; model leases do not count against `bg_concurrency`; over-budget fails fast with the plain message; Elevated cap 1, Critical cap 0; leak fixture on both pools; shutdown releases everything.
- *Pressure on a run:* Elevated halves the sample batch (min 1); the note appears only if a batch really ran reduced; Critical holds at the boundary and the "held" note is recorded; a run's lease notes reach the task.
- *Fallback:* MPS unavailable at load; `mps_unsupported_op` mid-run restarts on CPU from sample 0 with partial samples discarded; the result records `after_samples`; `cpu` requests never use MPS; sticky for the session.
- *Cancel and shutdown:* cancel acknowledged within one batch; ignoring worker killed at the grace; `request_stop()` with a worker mid-batch: all pids dead within the budget; `stop()` within the 4 s total (measured against the existing shutdown test pattern).
- *Install:* respx-mocked hosts with a redirect to a CDN host; a redirect to an unlisted host refused and audited as `egress_blocked`; `http://`, port, userinfo refused; `offline` refused up front; going offline mid-download gives `interrupted` with the partial kept; Range resume; hash mismatch deletes the file and never marks installed; existing verified files install offline; disk-space refusal; pickle-type file in a spec refused; only the install route can submit `model_install`.
- *Audit:* download hops have only allowlisted hosts, `bytes` and `hop`, no query, no `Location`; install writes one counts-only audit row.
- *Allowlist:* `request()` refuses model hosts and `download()` refuses provider hosts.
- *Contract:* no look-ahead (later bars altered, context hash unchanged); context above `max_context` refused, never truncated; flagged bars counted and passed as stored; volume rule (all measured: used; any missing: omitted with the reason, count and scope in the evidence); future timestamps for crypto, equity RTH, early close, holiday, 1D keys, month-aware 1M; `calibrated` cannot be true without an evaluation id; `requested_id == used_id`; the wording scan over every forecast string; OHLC-invalid output counted not repaired; non-finite output fails the run.
- *Architecture guards:* `quantora_engine` never imports `torch`, `transformers`, `huggingface_hub` or `safetensors` (an AST test next to `test_no_raw_http`, and a subprocess check that `torch` is not in `sys.modules` after the engine imports); the catalog validator tests; the vendored-tree hash test (3B).
- *API:* token and Host rejection, strict JSON, error shapes, 202 and reuse for install, `queued`/`loading` on load, `models.busy` and `force` on unload, OpenAPI regenerated and fresh.
- *Migration:* 005 applies on a populated 004 database, backup taken, tables as specified.

## 13. Delivery, cadence and milestones

**Cadence** (as in 2F): implementer tasks, one final whole-branch review, one fix wave, rulings recorded as decisions are made, **merge into local main only on the owner's word, never push.** Branch `feat/phase3a-models`, cut from the merged state (today's local branch is `phase-3`; the plan states the branch it is cut from). Implementers and the mid-review: **Grok 4.7 High** (slug `grok-4.7-high`). Final whole-branch review: **Grok 4.7 Extra High** (slug `grok-4.7-xhigh`). No Opus. No Sonnet for Phase 3A unless the owner changes this. Implementers run targeted tests and the full `make lint test` once at the end. The port 1420 dev app is never killed: any browser run first checks `lsof -i :1420`, and 3A needs no e2e.

**Commits** are conventional (`feat(engine): …`), with no `Co-Authored-By` and no assistant attribution of any kind (CLAUDE.md). Heavy work stays off the event loop (`asyncio.to_thread`); `EventBus.publish` stays on it.

| M | Content | Exit check |
|---|---|---|
| **M0** | Spike scripts and the owner-run spikes 1 to 6 (section 10); rulings file started | Each spike has a ruling (pass, or fail with its consequence) or is marked "not run, blocks M6" |
| **M1** | Protocol package, worker runtime, fake worker, `WorkerProcess` | Protocol, process, kill, orphan and socket-guard tests pass |
| **M2** | Profile fields, model pool and slots in `ResourceManager`, pressure rules, leak fixture | Resource and pressure tests pass |
| **M3** | Catalog and validator, registry, migration 005, `net/download.py`, `model_install`, allowlist split | Install, audit, allowlist and `no_raw_http` tests pass |
| **M4** | `ModelManager`, inputs, `forecast_run`, evidence, fallback, notes, sink | State, sequencing, fallback, contract and wording tests pass |
| **M5** | API, events, context wiring, shutdown, typegen, marker and Makefile change | API tests pass; shutdown within budget; types fresh |
| **M6** | Real `kronos-base` catalog entry and sizing constants from rulings; docs; owner checks listed | `make lint test` pristine; the rulings that replaced each provisional value are cited in code comments |

M1 to M5 are three or four implementer tasks (for example: protocol and process; resources and catalog and install; manager and contract; API and wiring), then one final review and one fix wave.

**Docs delivered with 3A**, per the repository's conventions: `MODEL_LIFECYCLE.md` (the engine-side facade, the wire protocol, `queued`, the residency lease), `RESOURCE_MANAGEMENT.md` (model pool, real profile values), `SECURITY.md` (model hosts, worker environment, socket guard), `DATA.md` (the models folder, migration 005, the volume rule), `DEPENDENCIES.md` (worker environment pins once spike 1 has them), `HARDWARE.md` (spike numbers), `KNOWN_LIMITATIONS.md` (environment step outside the gateway, a held run keeps its model in memory, fallback is whole-run, historical forecasts see revised bars, no resume across restart), `PROGRESS.md`, `VERIFICATION.md` (owner checks: install in Sync, refused offline, `nettop` on a worker, memory returned after unload, 16 GB Economy run), ADR 008 (worker protocol, residency lease, download path), and the rulings file.

## 14. Approaches considered

**Worker protocol.** *Chosen:* stdio JSON lines with `.npy` files. *A local socket or HTTP server in the worker:* a second listener to secure and a second port to manage, against the same job. *Python multiprocessing or shared memory:* ties the worker to the engine's interpreter and dependencies, which defeats the isolation that motivated ADR 004. *Arrow IPC for arrays:* pyarrow in every torch environment for under a megabyte of data.

**Memory accounting.** *Chosen:* a separate model pool with one residency lease per worker. *One shared pool:* a single model fills the engine budget on Economy. *A lease per run:* leaves warm idle models unaccounted and opens a gap on release.

**Where torch lives.** *Chosen:* only in worker environments, the engine never imports it. *A torch dependency in the engine behind a lazy import:* one wrong import loads a gigabyte into the process that holds the databases, and unloading a model could no longer return its memory.

**Download.** *Chosen:* `download()` in the gateway package with per-hop checks. *`huggingface_hub` inside the worker or engine:* its own network stack, outside the audit and the offline mode. *Following redirects in `request()`:* every provider call would silently gain a new behaviour.

**Environments.** *Chosen:* `make setup-models`, explicit. *In-app pip/uv:* a new network path with no audit and arbitrary code from a package index at runtime.

## 15. Risks

- **MPS misbehaves** (unsupported ops, memory growth). Mitigation: fallback is recorded and whole-run, `PYTORCH_ENABLE_MPS_FALLBACK=0` so it cannot hide, spike 1 and 2 before any claim.
- **Footprint does not show GPU memory**, so the lease underestimates. Spike 2 checks it against the system-level delta.
- **Kronos pins do not resolve on 3.12.** Ruling options in spike 1; the engine's interpreter does not move.
- **Hugging Face hosts change.** Install fails closed with a clear error; a reviewed edit adds the host.
- **Cancel is slow** inside a long batch. Kill-after-grace, stated honestly in the UI.
- **A held run keeps its model resident.** Documented; unload of idle models at Elevated is the main relief.
- **Environment disk size** (each torch environment is on the order of a gigabyte; unverified): checked in spike 1, shown in the model status.
- **Scope drift into 3B.** The boundary: 3A has no Kronos code path; the real catalog entry's `load` answers `models.no_worker` until 3B.

## 16. Left to the builder

Module and file names inside `models/` and `net/`; the exact packaging of the stdlib protocol (a uv path dependency or a workspace member), as long as there is one source of truth and the engine never imports torch; batch and deadline constants after spike 4; the fake worker's knob names; the exact `ModelStatus` field order; log wording; how `make setup-models` loops over worker folders; whether `ForecastSink` is a protocol or an ABC.

## 17. Approval

Approved by the owner on 2026-12-07. The decisions below stand as written:

- [x] D1: Chronos-Bolt small as the provisional alternative (spike 5 decides)
- [x] D2: in-app, user-initiated download in `sync` and `hybrid`; manual placement as the offline path
- [x] D3: the Forecast Lab defaults (400 context; horizon 48 intraday, 12 for 1D and longer; cap 512 and 120)
- [x] D4: worker environments from `make setup-models`, outside the app
- [x] D5 to D10: the platform calls above
- [x] The spike ground rules: which spikes the owner runs in their terminal, and when

The plan is `docs/superpowers/plans/2026-12-07-phase3a-models.md`. Implementation is on `feat/phase3a-models`. Nothing is merged without the owner's word, and nothing is pushed.
