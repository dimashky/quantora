# Phase 3A Models Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Execution already chosen:** the user said start implementing. Do not wait for another plan review. Implementers use Grok 4.7 High. Do **not** run the final whole-branch review (that is Grok 4.7 Extra High, later, plus one fix wave). Stop when the tasks below are green. No git worktree. Branch `feat/phase3a-models` cut from `phase-3` at `f73696c`. Do not merge. Do not push. Do not kill anything on port 1420.

**Goal:** A torch-free model platform that can install hash-pinned weights through the egress gateway, run a forecast in a separate process against a fake worker, cancel and unload it, and describe the result as uncalibrated evidence.

**Architecture:** The engine never imports torch. A stdlib-plus-pyarrow protocol package speaks JSON lines on stdio; arrays are temporary Arrow IPC files. `ModelManager` holds one residency lease per worker, separate from the engine memory pool. Install is a user-started task. There is no public forecast route.

**Tech Stack:** Python 3.12, FastAPI, pydantic, pyarrow (already pinned), numpy, httpx only inside `net/`, pytest, respx, uv.

**Spec:** `docs/superpowers/specs/2026-12-07-phase3a-models-design.md` (binding). Phase 1 design and `CLAUDE.md` bind everything this spec does not restate. Where the user locked a choice that differs from the spec, the lock wins; those locks are rulings R1 and R2 below.

## Global Constraints

- Local-first. No telemetry. No cloud backend. `tests/test_no_raw_http.py` stays green. The engine never imports `torch`, `transformers`, `huggingface_hub`, or `safetensors` (AST test plus a subprocess check that `torch` is not in `sys.modules` after importing the engine).
- `make lint` and `make test` pristine: ruff, `mypy --strict` on `quantora_engine` and on `workers/protocol/quantora_protocol`, no warnings. App lint stays green because 3A does not change the UI except generated OpenAPI types.
- Secrets never go to disk, env, argv, logs, the audit log, or exception text. Audit a secret change by name only. Never ask for, read, or handle an Alpaca key. Never use `~/Library/Application Support/Quantora`. Tests and spikes use a tmp `QUANTORA_DATA_DIR`.
- `update_settings`, `apply_profile`, and `set_network_mode` stay the only paths for settings and network mode. `apply_profile` calls `models.on_profile`. The pressure callback calls `models.on_pressure`. Going offline does not unload a resident model; `gateway.cancel_all` already ends a download.
- New migrations only. `004_scan_runs.sql` is the highest applied app migration. The new file is `store/migrations/app/005_models.sql`. Never edit 001–004. A `*.pre-v5.bak` is taken by the existing migrator.
- Engine shutdown stays inside 4 s. `request_stop()` calls `ModelManager.kill_all()` synchronously (SIGKILL, no await). `stop()` reaps and releases model leases in at most 0.2 s.
- Economy: `model_slots` 1, `model_idle_unload_s` 0, `default_samples` 10. One model runs at a time in every profile. Model leases are not counted against `bg_concurrency` and are never interactive.
- Honesty: evidence kind `model_forecast`; sample distributions; `calibrated` is false without an evaluation id; `requested_id == used_id`; no buy, sell, target, signal, recommend, guarantee, "will", or "going to" in any forecast string. No silent substitution, no silent truncation, no silent drop of flagged bars, no stored zero volume sent as a measurement. MPS-to-CPU fallback is whole-run and recorded. `PYTORCH_ENABLE_MPS_FALLBACK=0`.
- Fake worker in the default suite. The `model` marker is excluded by default (`not live and not model` in both `engine/pyproject.toml` `addopts` and the Makefile `test` target). Real Kronos tests, when they exist, use `model` and are not part of 3A's default run.
- Do not add baselines, Chronos, Forecast Lab UI, chart overlay, or Phase 3 benches beyond the spike scripts in `engine/bench/phase3a/`.
- Commits are conventional (`feat(engine):`, `fix(engine):`, `test(engine):`, `docs:`). No `Co-Authored-By`, no assistant attribution, no "Generated with" line. Do not commit secrets or unrelated dirty files.
- Heavy work (`read_bars`, calendar, hash, Arrow load) goes through `asyncio.to_thread`. `EventBus.publish` stays on the loop thread.
- **R1 (user lock, overrides design D9):** arrays travel as temporary Arrow IPC files, not `.npy`. pyarrow is already an engine dependency. The JSON message set is unchanged. Each `files` value is a relative name ending in `.arrow`.
- **R2 (user lock, overrides design D3 table):** Lab defaults carried on the request type: 1m/5m/15m/30m context 256 horizon 12; 1h/4h context 512 horizon 24; 1D context 256 horizon 20. Context above 512 is rejected. 1W and 1M stay at the design's 400 and 12 (the user did not restate them).
- **R3:** install audit detail is `{revision, files: <count>, bytes: <total>}` only. No paths, hashes, queries, or `Location` values. The `model_installs.files` column still stores the JSON map in the migration.
- **R4:** spawn `PATH` is exactly `/usr/bin:/bin:/usr/sbin:/sbin`. Thread caps (`OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `VECLIB_MAXIMUM_THREADS`, `NUMEXPR_NUM_THREADS`) equal the profile's `duckdb_threads`. The fake worker reads `<weights_dir>/scenario.json` when that file exists. The spawn environment is built from scratch and never inherited.
- **R5:** `EgressGateway`'s positional `allowlist` stays the provider set used by `request()`. `model_hosts` is keyword-only and is the only set `download()` accepts. `request()` still does not follow redirects.
- **R6:** new `Profile` fields are set on the three profiles. Dataclass defaults equal Economy so existing positional `Profile(...)` calls keep working. Update `tests/resources/test_profiles.py` to name the new fields.
- **R7:** `huggingface.co` may be written into `MODEL_HOSTS` before spike 1 (the design calls it certain). CDN hosts are written only after spike 1 records them. Until then a redirect to any other host fails closed with `network.host_not_allowed`.
- **R8:** provisional until a spike ruling replaces them: `sample_batch` economy 5, balanced 10, performance 25; unload grace 2 s; handshake timeout 60 s; cancel grace 5 s; batch deadline 30 s; residency safety factor 1.25; platform horizon ceiling 120; sample cap 100. These live in `quantora_engine/models/sizing.py` and nowhere else.
- Spikes that can change the allowlist (spike 1) finish before Task T3 hardcodes CDN hosts. Spikes that can change the budget (spike 2) finish before Task T6 replaces R8. The protocol transport is already locked (R1), so Task T1 does not wait for spike 4. If spike 1's redirect hosts are unbounded, or Kronos cannot run, or peak × 1.25 stays above 3072 MB after the design's cascade (smaller `sample_batch`, then CPU-only on Economy), record the ruling, block only T6 (and T3's CDN-host edit if hosts are unbounded), and finish every other task.

## Review Focus

1. A secret in the parent environment or the secret store must not appear in the worker's environment, argv, stderr, or the engine log. Task T1 tests this with a spawned fake worker.
2. `request()` refuses model hosts and does not follow redirects; `download()` refuses provider hosts; a redirect to an unlisted host is audited `egress_blocked` and not followed. Task T3.
3. Bars after `as_of` do not change the context hash; context above 512 is rejected and not truncated; a missing-volume bar is omitted, and its stored zero is not sent. Task T4.
4. An MPS failure mid-run discards partial samples and restarts from sample 0 on CPU; a `cpu` request never starts on MPS; `requested_id` equals `used_id`. Task T4.
5. `request_stop()` kills worker pids without awaiting, and `stop()` leaves both memory pools at 0 used within the 4 s budget. A Critical hold does not drop the residency lease while the run is held. Task T1 (kill) and Task T5 (shutdown).

---

### Task S0: Spike scripts and gating measurements

**Files:**
- Create: `engine/bench/phase3a/common.py`, `spike1_metadata.py`, `spike1_cpu.py`, `spike2_memory.py`, `spike3_contract.py`, `spike4_protocol.py`, `spike5_alternative.py`, `spike6_baselines.py`
- Create: `engine/tests/bench/test_phase3a_spikes_smoke.py`
- Create: `docs/superpowers/rulings/2026-12-07-phase3a-rulings.md`
- Create: `engine/bench/results/phase3a/` (JSON only when a spike actually ran; do not invent numbers)

**Interfaces:**
- Consumes: nothing from later tasks. Synthetic seeded OHLCV fixture written by `common.py` (numpy only, committed generator or a tiny `.npz` under `engine/bench/phase3a/fixtures/`).
- Produces: a rulings file. Each spike ends with one line `Ruling: spike N <pass|fail|not run> — <facts> — <consequence>`. Spike 1 also lists exact redirect hosts (hostnames only). Spike 2's pass line includes peak `phys_footprint` bytes per grid cell that ran, or says the grid did not run. `common.refuse_real_data_dir()` raises if `QUANTORA_DATA_DIR` is unset or is under `~/Library/Application Support/Quantora`. `HF_HOME` and throwaway venvs live under `tempfile.mkdtemp(prefix="quantora-phase3a-")` outside the repo.

- [ ] **Step 1: Write the failing smoke test**

`test_spike_scripts_refuse_the_real_data_dir` sets `QUANTORA_DATA_DIR` to `~/Library/Application Support/Quantora` and asserts `common.refuse_real_data_dir()` raises. `test_spike_scripts_exist` imports each `spikeN_*` module and asserts it has a `main`.

- [ ] **Step 2: Run it and confirm it fails** because `engine/bench/phase3a/common.py` does not exist.

Run from `engine/`: `uv run pytest tests/bench/test_phase3a_spikes_smoke.py -q`

- [ ] **Step 3: Implement the scripts.** The rulings file starts with R1–R8 copied from Global Constraints, then one `Ruling:` line per spike.

Metadata only for spike 1a: Hugging Face model API plus `HEAD` on each resolve URL, recording redirect hosts, commit ids, file names, sizes, and LFS sha256. No weight body. No `Authorization` header. No token printed.

Spike 1b–1c and spike 2 run only inside the throwaway venv, measuring the child with `quantora_engine.hardware.footprint.phys_footprint` from the engine env. If official Kronos cannot be installed or cannot finish the CPU reference, stop spike 2 and 3, write the fail ruling, and do not block T1–T5.

Spike 4's fake half is the T1 latency and shutdown tests, not a second implementation. The script records those numbers when T1 exists; until then the ruling says `not run, does not block T1 (transport locked by R1)`.

Spike 5 and spike 6 are scripts plus a ruling. They do not change 3A code. If they are not run, the ruling is `not run, does not block 3A`. Do not add Chronos or statsmodels to the engine.

- [ ] **Step 4: Run the smoke test.** Expected: PASS. Record every spike that was actually executed as JSON under `engine/bench/results/phase3a/` plus a `Ruling:` line.

- [ ] **Step 5: Commit** `test(engine): phase 3A spike harness` and, if measurements exist, `docs: phase 3A spike rulings`.

### Task T1: Protocol, worker process, fake worker

**Files:**
- Create: `engine/workers/protocol/pyproject.toml`, `engine/workers/protocol/quantora_protocol/__init__.py`, `messages.py`, `arrays.py`, `runtime.py`, `guard.py`, `fake.py`
- Modify: `engine/pyproject.toml` (path dependency `quantora-protocol`, and mypy override if needed), `engine/uv.lock` via `uv lock`
- Modify: `Makefile` lint so ruff and mypy also cover `workers/protocol/quantora_protocol`
- Create: `engine/quantora_engine/models/__init__.py`, `worker.py`
- Create: `engine/tests/models/test_protocol.py`, `test_worker.py`, `test_no_torch.py`

**Interfaces:**
- Consumes: R1, R4, R8. Design §5 message tables (exact field names).
- Produces:
  - `quantora_protocol.PROTOCOL_VERSION: int = 1`
  - Pydantic models `extra="forbid"`: `Init`, `ForecastCmd`, `Cancel`, `Unload`, `Ready`, `Batch`, `Done`, `Cancelled`, `ErrorMsg`, `Bye`. `parse_line(line: str) -> Message` rejects unknown type, unknown field, non-JSON, and a line longer than 1 MiB (`ProtocolError`).
  - `arrays.write_array(path: Path, values: np.ndarray) -> None` and `arrays.read_array(path: Path, root: Path) -> np.ndarray`. IPC file format. Schema metadata `quantora.shape` (JSON list) and `quantora.dtype` (`float64` or `int64` only). `read_array` resolves `path` and refuses anything outside `root`. No pickle, no `numpy.load`.
  - `guard.install()` patches `socket.socket.connect` and `socket.create_connection`. Unix sockets and loopback (`127.0.0.1`, `::1`) are allowed. Anything else raises `NetworkAttempt`.
  - `runtime.WorkerAdapter` protocol: `load(init: Init) -> Ready`, `run(cmd: ForecastCmd, cancel: threading.Event) -> None` (writes batches via the runtime's stdout callback), `release() -> None`. `runtime.serve(adapter)` reads stdin on a thread, treats EOF as `os._exit(0)`, and writes only JSON lines to stdout.
  - `fake.main()` implements the adapter. If `<weights_dir>/scenario.json` exists, honour `delay_s`, `crash_at_batch`, `mps_unsupported` (when `backend=="mps"`), `hang`, `ignore_cancel`, `non_finite`, `giant_line`, `network_attempt`, `outside_path`. Otherwise emit deterministic float64 samples from `seed` and the sample index: value `seed + index + step` so a rerun matches. `outputs` on ready is `sample_paths`.
  - `quantora_engine.models.worker.WorkerProcess`: `spawn` with `asyncio.create_subprocess_exec`, pipes, `start_new_session=False`, allowlist env (R4 plus `HOME` = `<data>/tmp/models/home`, `TMPDIR` = `<data>/tmp/models`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `HF_HUB_DISABLE_TELEMETRY=1`, `DO_NOT_TRACK=1`, `PYTORCH_ENABLE_MPS_FALLBACK=0`, `LANG`). `handshake`, `forecast`, `cancel`, `unload`, `kill` (sync SIGKILL under a lock), `reap`. Stderr lines capped at 2 KB into logger `quantora_engine.models.worker.<id>`. A bad stdout line kills the child and raises `models.worker_protocol`.
  - `build_worker_env(data_root: Path, threads: int) -> dict[str, str]`

- [ ] **Step 1: Failing tests (names exact)**

Protocol: `test_parse_rejects_unknown_field_and_unknown_type`, `test_parse_rejects_non_json_and_line_over_1mib`, `test_round_trip_each_message_type`, `test_arrow_round_trip_preserves_shape_and_dtype`, `test_read_array_refuses_path_outside_root`, `test_arrays_module_never_mentions_pickle_or_numpy_load`.

Worker: `test_handshake_ready`, `test_env_allowlist_excludes_secret_token_and_proxy` (parent env contains `ALPACA_SECRET`, `HF_TOKEN`, `HTTPS_PROXY`, and the secret store contains `alpaca.secret_key`; none of those strings appear in the child's `os.environ`, argv, or stderr), `test_stderr_is_drained_and_capped`, `test_stdout_garbage_kills_worker`, `test_eof_on_stdin_exits_child`, `test_kill_and_reap`, `test_socket_guard_refuses_connect` (fake scenario `network_attempt` reports `network_attempt`), `test_fake_samples_are_deterministic`, `test_fake_crash_mps_hang_ignore_cancel_nonfinite_giant_line_outside_path` (one test per knob is fine if the name lists the knob).

Architecture: `test_engine_source_does_not_import_torch_or_hub`, `test_importing_engine_does_not_load_torch`.

- [ ] **Step 2:** fail. **Step 3:** implement. `uv lock` after the path dependency. The engine imports `quantora_protocol` only; it does not import `fake` except tests that spawn `-m quantora_protocol.fake`. **Step 4:** `cd engine && uv run pytest tests/models/test_protocol.py tests/models/test_worker.py tests/models/test_no_torch.py -q` PASS, no warnings. **Step 5:** commit `feat(engine): model worker protocol and fake worker`.

### Task T2: Model memory pool and profile fields

**Files:**
- Create: `engine/quantora_engine/models/sizing.py` (R8 constants; this is the only home for those numbers)
- Modify: `engine/quantora_engine/resources/profiles.py`, `resources/manager.py`
- Modify: `engine/tests/resources/test_profiles.py`, `engine/tests/conftest.py` (`_no_resource_leaks` also asserts `model_used_mb == 0`)
- Create: `engine/tests/resources/test_model_pool.py`
- Consumes R6 and R8. Does not wait for spike 2. T6 replaces numbers later.

**Interfaces:**
- Produces: `Profile` fields `model_budget_mb` (3072 / 4096 / 6144), `model_slots` (1 / 2 / 3), `model_idle_unload_s` (0 / 120 / 600), `default_samples` (10 / 20 / 50), `sample_batch` (5 / 10 / 25, from `models/sizing.py`).
- `ResourceManager.lease`: `kind="model"` is checked and counted against `model_budget_mb` (`model_used_mb`), never `engine_budget_mb`. A model waiter blocked on the model pool does not block an engine-pool waiter, and the reverse. Model leases are excluded from the `bg_concurrency` count. A model estimate with `priority="interactive"` raises `OverBudget` (models are never interactive).
- Slot cap is `model_slots`, 1 under Elevated, 0 under Critical (the waiter waits; it is not failed). Over-budget fails fast. Model message: `This model needs about X GB; Economy allows 3.0 GB for models.` (use the profile's name and `model_budget_mb`). Engine message stays the one in `_check_budget` today.
- `snapshot()` keeps every existing key and adds `model_used_mb`, `model_budget_mb`, `model_slots`.
- `on_pressure` still notes halved batches only on non-interactive engine leases the way it does today. Do not invent a second note here; Task T4 owns forecast notes.

- [ ] **Step 1: Failing tests:** `test_profile_model_fields`, `test_model_pool_is_separate_from_engine_pool`, `test_model_lease_does_not_consume_bg_concurrency`, `test_model_over_budget_fails_fast_with_model_message`, `test_elevated_model_slots_one_critical_zero`, `test_blocked_model_waiter_does_not_stall_engine_pool`, `test_interactive_model_lease_is_refused`, `test_snapshot_reports_model_pool`, `test_leak_fixture_sees_model_pool` (a model lease still held at teardown fails the autouse fixture — assert the fixture's condition directly by reading `snapshot()` after release as well).
- [ ] **Step 2:** fail. **Step 3:** implement. Update the three equality assertions in `test_profiles.py`. **Step 4:** `cd engine && uv run pytest tests/resources/test_model_pool.py tests/resources/test_profiles.py tests/resources/test_manager.py -q` PASS. **Step 5:** commit `feat(engine): separate model memory pool`.

### Task T3: Catalog, migration 005, download, install

**Files:**
- Create: `engine/quantora_engine/models/catalog.py`, `registry.py`, `install.py`, `errors.py`
- Create: `engine/quantora_engine/net/download.py`
- Create: `engine/quantora_engine/store/migrations/app/005_models.sql` (the SQL in design §9, unchanged)
- Modify: `engine/quantora_engine/net/gateway.py` (R5, R7), `core/paths.py` (`models` and `model_tmp` properties; `ensure()` creates them), `Makefile` (`setup-models` target)
- Create: `engine/tests/models/test_catalog.py`, `test_download.py`, `test_install.py`, `engine/tests/store/test_migration_005.py`
- Modify: `engine/tests/net/` gateway tests only if a constructor call breaks. Do not change `request()` redirect behaviour.

**Interfaces:**
- Consumes: `EgressGateway` client, `AppDB.audit`, `TaskQueue.submit` / `active` (same shape as `submit_scan`). Spike 1 ruling for CDN hosts. If that ruling is missing or says unbounded, `MODEL_HOSTS = frozenset({"huggingface.co"})` only.
- Produces:
  - `WeightFile(repo_id, revision, path, sha256, bytes)`, `CodePin(repo, commit, vendor_tree_sha256)`, `MemoryPin`, `WorkerPin | None`, `SamplingLimits(temperature, top_p, top_k)`, `ModelSpec` (design §6.1 fields). `CATALOG: dict[str, ModelSpec] = {}` until T6.
  - `validate_spec(spec) -> None` raises `models.bad_spec` on a path that is not `.safetensors` or `.json`, a missing or non-hex sha256, a revision that is not 40 hex chars, or a resolve host other than one in `MODEL_HOSTS`.
  - `resolve_url(weight) -> str` = `https://huggingface.co/{repo_id}/resolve/{revision}/{path}` with no query and no userinfo.
  - `PROVIDER_HOSTS` = today's five hosts. `MODEL_HOSTS` = `huggingface.co` plus spike-1 CDN hosts. `EGRESS_ALLOWLIST` = the union. `request()` allows `PROVIDER_HOSTS` only. `download()` allows `MODEL_HOSTS` only.
  - `async EgressGateway.download(url, dest, *, expected_sha256, expected_bytes, provider, on_progress) -> None`. Per hop: mode, HTTPS, port 443, no userinfo, host in `MODEL_HOSTS`, at most 5 redirects. No `Authorization` header. Audit each hop kind `egress`, provider `huggingface`, fields `method, host, path, provider, ms, status, bytes, hop`. Never query, never `Location`. Refusal kind `egress_blocked`. `206` with a matching `Content-Range` resumes; anything else restarts. Hash once more after completion. Mismatch deletes the file and raises `models.checksum_mismatch`.
  - `submit_model_install(ectx, model_id) -> InstallStarted(task_id, reused)`. The only production caller is the route added in T5. This task may call it from tests. Priority background, 32 MB `io` lease, deduped per model id (second call returns the active task). Offline with any missing file: raise `BlockedByNetworkMode` before `queue.submit`, hint `Switch to Sync in Settings to download, or place the files in <models/id> and install again.` Files already matching the pin install with no network, including offline. Disk free &lt; 2 × missing bytes: `models.not_enough_disk`. Checkpoint after each file. Offline mid-download: task `interrupted`, partial kept. Cancel deletes the partial. Success writes `model_installs` and one audit row (R3) in one transaction.
  - `Registry.status(model_id) -> ModelStatus` from the catalog, the row, the disk hashes, and `engine/workers/<id>/.venv/.quantora-lock-sha` (SHA-256 of that worker's `uv.lock`). `missing` is a list of `environment`, `weights`, or both. `make setup-models` runs `uv sync --frozen` in each `engine/workers/*/ ` that has a `pyproject.toml` except `protocol/`, then writes the stamp. No model dirs yet: exit 0.

- [ ] **Step 1: Failing tests:** `test_validator_refuses_pickle_extension_bad_hash_and_short_revision`, `test_catalog_ids_do_not_include_kronos_mlx`, `test_request_refuses_model_host`, `test_download_refuses_provider_host`, `test_download_follows_redirect_only_inside_model_hosts`, `test_download_refuses_unlisted_redirect_and_audits_egress_blocked`, `test_download_refuses_http_port_and_userinfo`, `test_download_range_resume`, `test_download_hash_mismatch_deletes_file`, `test_download_audit_has_host_bytes_hop_and_no_query`, `test_install_offline_refused_before_queue_when_files_missing`, `test_install_existing_files_work_offline`, `test_install_interrupted_keeps_partial`, `test_install_checksum_mismatch_does_not_mark_installed`, `test_install_disk_space_refused`, `test_install_audit_row_is_counts_only`, `test_only_install_route_submits_model_install` (AST: production call sites of `submit_model_install` are `api/routes/models.py` only; until T5 the test allows `models/install.py` to define it and forbids `context.py` and `__main__.py`), `test_migration_005_on_populated_004`.
- [ ] **Step 2:** fail. **Step 3:** implement. Copy CDN hosts only from the spike 1 ruling. **Step 4:** `cd engine && uv run pytest tests/models/test_catalog.py tests/models/test_download.py tests/models/test_install.py tests/store/test_migration_005.py tests/test_no_raw_http.py -q` and the existing gateway tests. **Step 5:** commit `feat(engine): model catalog, verified download, and install task`.

### Task T4: Manager, inputs, forecast contract, sink

**Files:**
- Create: `engine/quantora_engine/models/manager.py`, `inputs.py`, `contract.py`, `task.py`, `sink.py`
- Create: `engine/quantora_engine/core/evidence.py` (`EvidenceKind` literal). Do not change `analysis/evidence.py` `EvidenceMeta.kind`.
- Create: `engine/tests/models/test_manager.py`, `test_contract.py`, `test_wording.py`
- Modify: `engine/quantora_engine/context.py` only as far as constructing the manager is required for these tests. Prefer constructing `ModelManager` in tests with fakes. Full context wiring is T5 if it would collide with T3's context edits. T3 does not edit `context.py`. T4 may add the manager object and the two task registrations if T5 would otherwise have no seam; keep route handlers out.

**Interfaces:**
- Consumes: `WorkerProcess`, `ResourceManager` model lease, `ModelSpec`, `Registry`, `sizing` constants, `read_bars`, `flag_page`, `SessionCalendar`, `bar_end_ms`.
- Produces:
  - `ForecastRequest`, `ResolvedRequest`, `ModelInput`, `ForecastResult`, `ForecastEvidence` as design §8, pydantic `extra="forbid"`. `LAB_DEFAULTS` map per R2 in `contract.py`. `effective_max_context(spec) -> int` is `min(spec.max_context, 512)`.
  - `ForecastSink` protocol `async save(result: ForecastResult) -> str`. `MemorySink` for tests.
  - `build_input(...) -> ModelInput` in a thread: `read_bars(before=as_of+1, limit=context_bars)`. Volume `auto` sends volume and turnover only when no context bar is flagged `missing_volume`; `omit` always omits. Evidence says `volume.used`, the reason, the missing count, and `volume_scope` when used. Future timestamps: crypto via `bar_end_ms`; equities via `SessionCalendar` (regular, early close, holiday; 1h/4h anchored 09:30 America/New_York; 1D at 00:00 New York; 1M month-aware).
  - `ModelManager` states exactly as design §7.2. `load`, `unload(force=False)`, `run(request) -> ForecastResult`, `kill_all()`, `async reap_all()`, `on_profile`, `on_pressure`, `status()`. One residency lease from `loading` until the process is reaped, estimate `ceil(peak_mb * 1.25)`. A run takes no second model lease. The run task takes a 32 MB `io` lease. Before each batch, batch size is `max(1, profile.sample_batch * lease.batch_rows // profile.batch_rows)`. Drop the generic halved note unless a batch actually ran reduced. Note text when it did: `sample batches reduced under memory pressure`. Critical hold note: `held for Ns due to memory pressure`.
  - Fallback design §7.5. Sticky CPU for the engine session after a fallback. `failed` is not stored. Pending runs on crash fail with the same error and are not retried.
  - `forecast_run` task: not resumable across restart (`interrupted`). No public route.
  - Wording scanner `forbidden_forecast_words(text: str) -> list[str]` used by the test over every caveat, note, and error message the package can emit. Caveat strings include the two sentences in design §8.5. `calibration.calibrated` can be true only with a non-null `evaluation_id`; the model validator enforces it.
  - Output quality: non-finite values raise `models.bad_output`. OHLC-invalid output bars and negative volumes are counted on the evidence and not repaired.

- [ ] **Step 1: Failing tests (names exact):** `test_every_manager_transition`, `test_queued_while_slot_pool_or_lane_busy`, `test_sequential_second_model_waits`, `test_idle_timer_economy_balanced_performance` (fake clock), `test_economy_does_not_reload_between_already_submitted_requests`, `test_lru_idle_eviction`, `test_profile_change_unloads_extra_idle_models`, `test_failed_clears_on_next_load`, `test_crash_fails_pending_runs_once`, `test_no_lookahead_context_hash`, `test_context_above_512_refused_not_truncated`, `test_flagged_bars_passed_and_counted`, `test_volume_omitted_when_any_bar_missing`, `test_volume_used_when_all_measured`, `test_lab_defaults_match_locked_table`, `test_future_timestamps_crypto_equity_early_close_holiday_daily_monthly`, `test_calibrated_requires_evaluation_id`, `test_requested_id_equals_used_id`, `test_wording_scan_rejects_forbidden_words`, `test_ohlc_invalid_output_counted_not_repaired`, `test_nonfinite_output_fails_run`, `test_mps_unavailable_loads_cpu`, `test_mps_unsupported_restarts_from_sample_zero`, `test_cpu_request_never_uses_mps`, `test_fallback_sticky_for_session`, `test_elevated_halves_batch_and_notes_only_when_reduced`, `test_critical_holds_and_records_held_note`, `test_cancel_within_one_batch`, `test_ignore_cancel_killed_at_grace`.
- [ ] **Step 2:** fail. **Step 3:** implement against the fake worker only. **Step 4:** `cd engine && uv run pytest tests/models/test_manager.py tests/models/test_contract.py tests/models/test_wording.py -q` PASS. **Step 5:** commit `feat(engine): model manager and forecast contract`.

### Task T5: API, events, wiring, marker, docs

**Files:**
- Create: `engine/quantora_engine/api/routes/models.py`
- Modify: `api/app.py` (router), `context.py` (`self.models`, register `model_install` and `forecast_run`, `apply_profile` → `on_profile`, `_on_sample` → `on_pressure`, `request_stop` → `kill_all`, `stop` → `reap_all`, startup sweep of `<data>/tmp/models/<run_id>`), `pyproject.toml` markers and addopts, `Makefile` `test` target
- Create: `engine/tests/api/test_models_api.py`, `engine/tests/models/test_shutdown.py`
- Modify docs listed in design §13: `MODEL_LIFECYCLE.md`, `RESOURCE_MANAGEMENT.md`, `SECURITY.md`, `DATA.md`, `DEPENDENCIES.md`, `HARDWARE.md`, `KNOWN_LIMITATIONS.md`, `PROGRESS.md`, `VERIFICATION.md`, `docs/adr/008-model-platform.md`. ADR 005 gets one sentence that model downloads use `download()` and `MODEL_HOSTS`, and that `request()` is unchanged. Do not rewrite ADR 005.
- Run `make typegen` and commit generated app types in their own commit if they change.

**Interfaces:**
- Consumes: `ModelManager`, `submit_model_install`, `Registry`.
- Produces the routes in design §9: `GET /models`, `POST /models/{id}/install`, `POST /models/{id}/load` body `{backend: "auto"|"cpu"}`, `POST /models/{id}/unload` body `{force: bool}`. Event `model.state` with fields `{id, state, backend, pending_runs, idle_unload_at, error, revision}` on every transition, not coalesced. Error codes listed in design §9, each an `EngineError` with a plain message and a hint. Unknown model 404 `models.unknown`. Load of a spec with `worker is None` is 409 `models.no_worker`. Install 202 `{task_id, reused}`. Unload while running without force is 409 `models.busy`.
- OpenAPI stays strict. Token and Host checks are the existing middleware (do not reimplement them).

- [ ] **Step 1: Failing tests:** `test_models_requires_token_and_host`, `test_models_error_shape`, `test_get_models_empty_catalog`, `test_install_202_and_reuse`, `test_install_offline_409`, `test_load_unknown_404`, `test_load_not_installed`, `test_load_env_missing`, `test_load_no_worker`, `test_load_over_budget_422`, `test_unload_busy_and_force`, `test_model_state_event_on_transition`, `test_strict_json_rejects_extra_field`, `test_request_stop_kills_worker_within_budget`, `test_stop_releases_model_lease`.
- [ ] **Step 2:** fail. **Step 3:** implement, docs, `make typegen`. **Step 4:** `cd engine && uv run pytest tests/api/test_models_api.py tests/models/test_shutdown.py -q` then `make lint` and `make test` from the repo root. Output must be pristine. **Step 5:** commits `feat(engine): model HTTP API and shutdown`, `chore(app): regenerate engine types for models` (only if types changed), `docs: phase 3A model platform`.

### Task T6: Real pins only if spikes passed

**Files:** `engine/quantora_engine/models/catalog.py` (data only), `models/sizing.py` if a ruling replaced R8, comments citing the ruling, `docs/DEPENDENCIES.md`, `docs/HARDWARE.md`, the rulings file.

**Interfaces:** One `kronos-base` `ModelSpec` whose `worker` is `None` (load returns `models.no_worker`). Weights and code pin copied from spike 1's JSON. `sample_batch` and any peak used in `MemoryPin` copied from spike 2. No Kronos Python, no vendor tree (that is 3B). A test `test_kronos_base_pin_matches_spike_json` reads `engine/bench/results/phase3a/` and is marked `model` so `make test` skips it. An unmarked test `test_kronos_base_load_says_no_worker` uses the catalog entry if it exists and skips if T6 was blocked.

- [ ] **Step 1:** If the rulings say spike 1 or 2 failed closed (unbounded hosts, Kronos cannot run, Economy peak still over 3072 MB after the cascade), do not add the entry. Append `Ruling: T6 blocked — <reason> — M1–M5 still ship the fake platform`. Skip the rest of this task.
- [ ] **Step 2:** Failing `test_kronos_base_load_says_no_worker`. **Step 3:** data-only spec. **Step 4:** unmarked tests pass; `uv run pytest -m model -q` is allowed to skip if weights are absent. **Step 5:** commit `feat(engine): pin kronos-base without a worker`.

---

## Final review (not a task)

Do not run it in this session. After T1–T5 (and T6 if it was not blocked) are green, stop. The later review is one pass on Grok 4.7 Extra High over the whole branch, then one fix wave. Nothing is merged and nothing is pushed without the owner's word.

## Spec coverage check

| Spec section | Task |
|---|---|
| §5 protocol, process, cancel, Arrow under R1 | T1 |
| §6 catalog, install, download, allowlist, setup-models | T3 |
| §7 manager, pool, pressure, fallback, no substitution | T2, T4 |
| §8 contract, evidence, sink, Lab defaults under R2 | T4 |
| §9 API, event, migration 005 | T3 (SQL), T5 (routes) |
| §10 spikes | S0; T6 consumes 1 and 2 |
| §12 tests and marker | every task; marker in T5 |
| §13 docs | T5; spike numbers in S0 and T6 |
| 3B–3F out of scope | not tasks |
