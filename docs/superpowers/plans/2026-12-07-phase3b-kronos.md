# Phase 3B: Official Kronos Adapter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `kronos-base` real: the official Kronos code, vendored at its pin, running in its own worker process, loading and forecasting through the 3A platform on MPS first and CPU as the reference, with fallback recorded.

**Architecture:** A torch-only worker package `engine/workers/kronos/` (own venv, own `uv.lock`, vendored official tree) implements the 3A `WorkerAdapter` over the existing stdio protocol. The engine side gains a real input builder from stored bars, a worker command for `kronos`, richer evidence, and measured sizing. The engine never imports torch.

**Tech Stack:** Python 3.12 (`>=3.12,<3.13`), uv, torch 2.15.0 (MPS and CPU), pandas 2.2.2, the vendored official Kronos at `67b630e67f6a18c9e9be918d9b4337c960db1e9a`, the existing `quantora_protocol` (JSON lines plus Arrow IPC), pytest, ruff, mypy strict.

Design: `docs/superpowers/specs/2026-12-07-phase3b-kronos-design.md` (the 3B addendum). It wins over the handoff; the 3A design (`2026-12-07-phase3a-models-design.md`) wins over the addendum where the addendum is silent. Rulings go to `docs/superpowers/rulings/2026-12-07-phase3b-rulings.md`, one `Ruling:` line per decision, citing JSON paths for measurements.

## Global Constraints

Every task's requirements include this section.

- Local-first. Inference never touches the network. The engine package never imports `torch`, `transformers`, `huggingface_hub` or `safetensors` (`tests/models/test_no_torch.py` stays green). Torch lives only in `engine/workers/kronos/`.
- Official Kronos only, vendored at commit `67b630e67f6a18c9e9be918d9b4337c960db1e9a` (shiyu-coder/Kronos, MIT licence file kept). No unofficial Kronos-MLX. Vendored files are byte-identical to upstream; a default-suite test hashes the vendored tree against the pin.
- Weights are pinned in `engine/quantora_engine/models/catalog.py` already (revisions and SHA-256). Do not download weights. Weights are already in a local Hugging Face cache: `QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub` on this machine (folders `models--NeoQuasar--Kronos-base/snapshots/2b554741eca47781b64468546e77fef3e85130e6/` and `models--NeoQuasar--Kronos-Tokenizer-base/snapshots/0e0117387f39004a9016484a186a908917e22426/`). If it is missing, record the exact owner command and do not fake a measurement or a green run.
- Tests, benches and spikes use a temporary `QUANTORA_DATA_DIR`. Never `~/Library/Application Support/Quantora/`. Never ask for, read or handle an Alpaca key. Never touch port 1420 (the user's dev app); do not start or kill anything on it.
- Python engine: uv, `make setup` is the only engine install path. The worker venv comes from `make setup-models` (`uv sync --frozen` inside `engine/workers/kronos/`, which writes `.venv/.quantora-lock-sha`). Network is allowed for `uv lock` and `uv sync` of the worker (package install). Inference and tests never use the network.
- Sandbox: the agent sandbox hides Metal (MPS reports unavailable) and blocks uv from touching `.venv`. Run uv commands, anything with MPS and the engine-process tests with the Shell tool's `required_permissions: ["all"]` (or `["full_network"]` when only the network is needed).
- Honesty (spec 3.5 and 5.2): evidence kind `model_forecast`; sample distributions are not calibrated probabilities; no buy, sell, target, signal, recommend, guarantee, "will" or "going to" wording in any user-facing string (`forbidden_forecast_words` in `models/contract.py` is the guard; every new string is scanned by a test); volume omitted when any context bar lacks measured volume, and said so; no silent model swap; backend fallback recorded; context over 512 bars is rejected, never truncated; flagged data is passed as stored and counted, never fixed.
- No look-ahead: the context uses only bars with `ts <= as_of`.
- Secrets never go to disk, env vars, argv, logs, the audit log or exception text. The worker environment stays the 3A allowlist.
- Constants for sizing live in `quantora_engine/models/sizing.py` and nowhere else (the 1.25 safety factor, grace periods, batch sizes, ceilings).
- Commits are conventional (`feat(engine): ...`, `test(engine): ...`, `docs: ...`). No `Co-Authored-By`, no "Generated with", no assistant attribution of any kind in the message or body. **In this environment `git commit` appends an assistant co-author trailer by itself. Do not use `git commit`.** After `git add`, commit with `/tmp/q3b-commit.sh "subject" ["body"]`, which uses git plumbing, and check `git log -1 --format=%B` shows no trailer. Do not push. Do not merge. Stay on branch `feat/phase3b-kronos`.
- `make lint test` output must be pristine (ruff, mypy strict, no warnings). Heavy tests may be marked `slow` but still run. Tests that load weights carry marker `model` (excluded by default; `addopts` already says `-m "not live and not model"`).
- Do not write a README or any documentation this plan does not name. Docs are Task 7 only (plus rulings lines, which the controller writes).
- Call Context7 (`user-context7`: `resolve-library-id`, then `query-docs`) before writing code against torch, huggingface_hub, pandas or uv APIs. Already fetched and safe to rely on: `torch.mps.empty_cache()`, `torch.mps.manual_seed(seed)`, `torch.mps.current_allocated_memory()`, `torch.mps.driver_allocated_memory()`, `torch.mps.synchronize()` exist; `PyTorchModelHubMixin.from_pretrained(<local directory>)` loads `model.safetensors` from that directory and makes no network call; `uv sync --frozen` reads the lock without resolving.
- Heavy work stays off the event loop (`asyncio.to_thread`); `EventBus.publish` stays on it.

## Existing code you will touch (read before starting)

- `engine/workers/protocol/quantora_protocol/{messages,runtime,arrays,fake,guard}.py`: `Init`, `ForecastCmd`, `ForecastParams`, `Ready`, `Batch`, `Done`, `Cancelled`, `ErrorMsg`, `AdapterError`, `WorkerAdapter` (`load(init) -> Ready`, `run(cmd, cancel) -> None`, `release() -> None`), `serve(adapter)`, `write_array(path, ndarray)` and `read_array(path, root)` (float64 or int64 only).
- `engine/quantora_engine/models/{catalog,manager,inputs,contract,sizing,task,install,registry,worker,errors}.py`.
- `engine/quantora_engine/resources/{manager,profiles}.py`; `engine/quantora_engine/data/{bars,flags,calendar,coverage,derive}.py`; `engine/quantora_engine/data/providers/base.py` (`TF_MS`, `bar_end_ms`).
- `engine/tests/models/test_manager.py` (how a fake spec is pinned and run), `engine/tests/conftest.py` (`ctx`, `auth`, `paths`, the leak fixture).
- Kronos at the pin: `/tmp/quantora-phase3a-kronos-R7t7/Kronos/model/{kronos,module}.py` (a clone at the pinned commit).

---

### Task 1: Worker environment and vendored tree (T1)

**Files:**
- Create: `engine/workers/kronos/pyproject.toml`, `engine/workers/kronos/uv.lock` (by `uv lock`), `engine/workers/kronos/quantora_kronos/__init__.py`, `engine/workers/kronos/quantora_kronos/pins.py`
- Create: `engine/workers/kronos/vendor/model/{__init__,kronos,module}.py`, `engine/workers/kronos/vendor/LICENSE` (byte-identical copies from the pinned commit)
- Create: `engine/quantora_engine/models/vendor.py`
- Modify: `engine/quantora_engine/models/catalog.py` (add `vendor_tree_sha256` to `ModelSpec`, set it for kronos-base), `engine/pyproject.toml` (ruff `extend-exclude = ["workers/kronos/vendor"]`; pytest `pythonpath = ["workers/kronos"]`)
- Test: `engine/tests/models/test_vendor.py`

**Interfaces:**
- Produces: `quantora_engine.models.vendor.vendor_tree_sha256(root: Path) -> str` (SHA-256 over lines `f"{relative_posix_path}\0{sha256_of_file}\n"` for every regular file under `root`, sorted by relative path, `__pycache__` and `.pyc` skipped); `python -m quantora_engine.models.vendor <dir>` prints it.
- Produces: `ModelSpec.vendor_tree_sha256: str | None = None`.
- Produces: `quantora_kronos.pins` with `CODE_REPO`, `CODE_COMMIT`, `MODEL_REPO`, `MODEL_REVISION`, `TOKENIZER_REPO`, `TOKENIZER_REVISION`, `MAX_CONTEXT = 512`, `OUTPUT_CHANNELS = ("open", "high", "low", "close", "volume", "amount")`, `ADAPTER_VERSION = "0.1.0"` (plain constants, no imports of torch).
- Produces: `engine/workers/kronos/.venv/bin/python` with torch, pandas, einops, huggingface_hub, safetensors, tqdm, numpy, `quantora_protocol` and `quantora_kronos` importable, and `.venv/.quantora-lock-sha` stamped by `make setup-models`.

Pins for `pyproject.toml` (the Kronos requirements file at the pin plus what 3A's throwaway venv proved): `torch==2.15.0`, `numpy==2.5.5`, `pandas==2.2.2`, `einops==0.8.1`, `huggingface_hub==0.33.1`, `safetensors==0.6.2`, `tqdm==4.67.1`, `quantora-protocol` (path dependency `../protocol`, editable), `requires-python = ">=3.12,<3.13"`, hatchling build with `packages = ["quantora_kronos"]`. If a pin does not resolve for macOS arm64 on Python 3.12, stop and report BLOCKED with the resolver error; do not loosen it yourself.

- [ ] **Step 1: Write the failing tests** in `engine/tests/models/test_vendor.py`:

```python
"""The vendored Kronos tree is the pinned upstream tree and nothing else."""

import hashlib
from pathlib import Path

from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.vendor import vendor_tree_sha256

VENDOR = Path(__file__).resolve().parents[2] / "workers" / "kronos" / "vendor"


def test_vendored_tree_matches_the_pin() -> None:
    spec = CATALOG["kronos-base"]
    assert spec.vendor_tree_sha256 is not None
    assert vendor_tree_sha256(VENDOR) == spec.vendor_tree_sha256


def test_vendored_tree_holds_only_model_and_licence() -> None:
    files = sorted(p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*") if p.is_file())
    assert files == ["LICENSE", "model/__init__.py", "model/kronos.py", "model/module.py"]


def test_licence_is_mit() -> None:
    assert (VENDOR / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


def test_hash_changes_when_a_vendored_byte_changes(tmp_path: Path) -> None:
    copy = tmp_path / "vendor"
    for path in VENDOR.rglob("*"):
        if path.is_file():
            target = copy / path.relative_to(VENDOR)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    before = vendor_tree_sha256(copy)
    assert before == vendor_tree_sha256(VENDOR)
    (copy / "model" / "kronos.py").write_bytes(
        (copy / "model" / "kronos.py").read_bytes() + b"\n#"
    )
    assert vendor_tree_sha256(copy) != before


def test_kronos_catalog_code_pin() -> None:
    spec = CATALOG["kronos-base"]
    assert spec.code_repo == "shiyu-coder/Kronos"
    assert spec.code_commit == "67b630e67f6a18c9e9be918d9b4337c960db1e9a"
    assert hashlib.sha256(b"").hexdigest()  # sanity: hashlib available
```

- [ ] **Step 2: Run to verify they fail.** `cd engine && uv run --frozen pytest tests/models/test_vendor.py -q` (permissions `all`). Expected: ImportError for `quantora_engine.models.vendor`.
- [ ] **Step 3: Vendor the tree.** Confirm `git -C /tmp/quantora-phase3a-kronos-R7t7/Kronos rev-parse HEAD` is the pinned commit and `git status --short` is empty there (otherwise `git clone https://github.com/shiyu-coder/Kronos` into a temp folder and `git checkout 67b630e67f6a18c9e9be918d9b4337c960db1e9a`, network allowed for this). Copy `LICENSE` and `model/__init__.py`, `model/kronos.py`, `model/module.py` unchanged. Verify each copy with `git -C <clone> show 67b630e67f6a18c9e9be918d9b4337c960db1e9a:model/kronos.py | cmp - engine/workers/kronos/vendor/model/kronos.py` (and the same for the others and `LICENSE`).
- [ ] **Step 4: Implement `vendor.py`** (hash function and a `__main__` that prints it for a directory), add `vendor_tree_sha256` to `ModelSpec` (default `None`), run `python -m quantora_engine.models.vendor engine/workers/kronos/vendor`, and write the printed hash into the kronos-base entry.
- [ ] **Step 5: Config.** Ruff `extend-exclude`, pytest `pythonpath`, `pins.py`, `__init__.py` (`__version__ = ADAPTER_VERSION` re-exported). Write `pyproject.toml` as above, then `cd engine/workers/kronos && uv lock` (network). Commit `uv.lock`.
- [ ] **Step 6: Build the environment.** From the repo root run `make setup-models` (network, `all` permissions). Then confirm: `engine/workers/kronos/.venv/bin/python -c "import torch, pandas, einops, huggingface_hub, safetensors, quantora_protocol, quantora_kronos; print(torch.__version__)"` prints `2.15.0`; `cat engine/workers/kronos/.venv/.quantora-lock-sha` equals `shasum -a 256 engine/workers/kronos/uv.lock`; `models.registry.environment_ready("kronos")` is true (check with `uv run python -c`). Also confirm `uv run --frozen python -c "import sys; import quantora_engine; print('torch' in sys.modules)"` in the engine venv prints `False`.
- [ ] **Step 7: Run** `cd engine && uv run --frozen pytest tests/models -q` and `uv run --frozen ruff check . && uv run --frozen ruff format --check .` (all permissions). Expected: pass; ruff does not look inside `vendor/`.
- [ ] **Step 8: Commit** in two commits: `feat(engine): vendor official Kronos at the pinned commit` (vendor tree, `vendor.py`, catalog field, ruff and pytest config, `test_vendor.py`) and `feat(engine): kronos worker environment` (`pyproject.toml`, `uv.lock`, `quantora_kronos/`).

---

### Task 2: M0 spikes: input contract, memory (rest), protocol (fake half)

**Files:**
- Create: `engine/bench/phase3b/common.py`, `engine/bench/phase3b/kronos_cell.py` (runs inside the worker venv), `engine/bench/phase3b/spike3_contract.py`, `engine/bench/phase3b/spike2_memory.py`, `engine/bench/phase3b/spike4_protocol.py`
- Create results: `engine/bench/results/phase3b/{spike3_contract,spike2_memory,spike4a_protocol}.json`
- Test: `engine/tests/bench/test_phase3b_common.py` (pure helpers only)

Scripts are written and run by you. The controller writes the `Ruling:` lines from your JSON; return the numbers, not conclusions you invented. Every script refuses to start unless `QUANTORA_DATA_DIR` names a temporary folder (use `refuse_real_data_dir` the way `bench/phase3a/common.py` does), never reads an Alpaca key, and never downloads: weights are read from `QUANTORA_HF_CACHE` (hub layout) and loaded by passing the snapshot **directories** to `KronosTokenizer.from_pretrained(<dir>)` and `Kronos.from_pretrained(<dir>)` from the vendored tree (`engine/workers/kronos/vendor` on `sys.path`), with `HF_HUB_OFFLINE=1`. If the cache or the worker venv is missing, write the JSON with `"status": "not_run"` and the exact owner command, exit 0, and do not invent numbers.

**Interfaces:**
- Produces in `common.py`: `repo_root() -> Path`, `worker_python() -> Path` (`engine/workers/kronos/.venv/bin/python`), `snapshot_dirs() -> tuple[Path, Path]` (model dir, tokenizer dir from `QUANTORA_HF_CACHE` and the catalog revisions in `quantora_engine.models.catalog.CATALOG["kronos-base"].weights`), `machine() -> dict` (chip via `sysctl -n machdep.cpu.brand_string`, memory, macOS, python, torch if importable, git commit and dirty flag), `synthetic_ohlcv(n: int, seed: int, *, flat: bool = False) -> pandas.DataFrame` (seeded random-walk OHLCV with volume, no `amount` column), `write_json(name, payload)` into `engine/bench/results/phase3b/`.
- Produces `kronos_cell.py`: `python kronos_cell.py --backend {cpu,mps} --context N --horizon H --batch B [--samples S] [--seed X] [--mode {singles,batch}]` loads the model once, runs one warm-up call (recorded separately as the first run), then the timed run, prints one JSON line `CELL {...}` with `import_s`, `load_s`, `first_run_s`, `steady_run_s`, `shape`, `finite`, `torch_mps_allocated`, `torch_mps_driver` (null on CPU), and exits. The harness measures the child from outside.

Use `proc_pid_rusage` through `quantora_engine.hardware.footprint.phys_footprint(pid)` in the harness (engine venv), polling every 50 ms.

- [ ] **Step 1: Failing test** for the pure helpers (`synthetic_ohlcv` is deterministic for a seed; `flat=True` gives identical OHLC; `refuse_real_data_dir` raises for the real folder). Run it red, then implement `common.py`, run green.
- [ ] **Step 2: Spike 3** (`spike3_contract.py`, runs cells through `kronos_cell`-style code in the worker venv, results collected into one JSON). Sections, each a key in the JSON:
  - `a_513`: context 513 bars, horizon 12, seed 7, CPU. Record whether it raises, and whether the output equals the run on the last 512 bars with the same seed (`np.allclose` and exact equality).
  - `b_flat`: context 128 flat OHLC (all equal) with real volume; context 128 flat volume; record finite or not, the output range, any exception text (first 200 chars). Also contexts of 1, 2, 8, 32 and 64 bars on a random walk: finite or not.
  - `c_timestamps`: 30m equity-like fixture of 256 bars across the March DST change (09:30 to 15:30 New York, 13 bars a day), horizon 24, 20 samples each, **same per-sample seeds**: (i) wall clock in America/New_York, (ii) wall clock in UTC. Compare to the spread of two **different** seeds on input (i). Report the median absolute difference of the close path divided by the cross-sample standard deviation, for tz-vs-tz and for seed-vs-seed. Also run with a gap (a missing day) to confirm no error.
  - `d_volume`: three runs, same seed, 20 samples, horizon 24, three fixtures: real volume (OHLCV, no `amount`, so the model derives it), zero volume (explicit zeros for `volume` and `amount`), omitted volume (OHLC only; the official code zero-fills). Report the shift of the median close at the horizon divided by the cross-sample standard deviation, between real and omitted, and real and zero, per fixture; also whether omitted equals zero exactly at the same seed. Record the official derivation `amount = volume * mean(open, high, low, close)` by comparing a run with `amount` supplied against a run without it.
  - `e_samples`: (1) averaging: `sample_count=5` against the mean of five single draws at five seeds is not the same thing; record that `sample_count=5` returns one averaged path (shape `[H, 6]`) and that its dispersion across repeats is smaller than that of single draws. (2) batching: on three fixtures (random walk, trending, high-volatility), 50 draws as a loop of 50 single `predict` calls (seeds `seed_for(7, i)`) versus 50 draws as `predict_batch` of 10 duplicated frames x 5 batches. Two-sample Kolmogorov-Smirnov on the close at the final step (implement D and the asymptotic p in numpy; no scipy), mean and standard deviation ratio. Also report one row of a batch compared with a single call at the same seed (are they equal? they need not be).
  - `f_seed`: CPU twice in fresh processes with `torch.manual_seed(7)`; MPS twice in fresh processes; MPS with `torch.manual_seed(7)` only versus `torch.mps.manual_seed(7)` as well; CPU and MPS compared (max abs and relative difference); no seed twice (differs). Report SHA-256 of the float64 bytes of each output.
  - `g_cost`: seconds for one single-sample call at horizons 1, 12, 48, 120, contexts 400 and 512, both backends, three repeats each after a warm-up; least-squares `t = a + b*H` per backend and context with `a` and `b`.
  - `h_output`: over 100 single draws at horizon 48 on the random-walk fixture, the count of OHLC-invalid bars (high below open, close or low; low above open, close or high) and of negative volume values, as a share of all bars; also whether any non-finite value appeared.
  Use `QUANTORA_SPIKE_QUICK=1` to cut repeats for a smoke run; the committed JSON must come from a full run.
- [ ] **Step 3: Spike 2** (`spike2_memory.py`, in the engine venv, spawning `kronos_cell.py` in the worker venv, measuring from outside). Fresh process per cell. Grid, both backends: context {128, 512} x horizon {1, 48, 120} x batch {1, 5, 10}, plus context 512 x horizon 120 x batch 25. A cell that exceeds 900 s is killed and recorded as `"timeout"`. For batch cells use `mode=batch` (`predict_batch`, duplicated frames); if spike 3 shows batching invalid, that is the controller's call: still run the grid and mark `mode`. Per cell record the child's reported times plus `peak_footprint_bytes` (from the 50 ms poll), `footprint_after_load_bytes` (the poll value when the child prints a `LOADED` line before running), `baseline_footprint_bytes`. Also: (a) time `hashlib.sha256` over the two `model.safetensors` files; (b) memory returned: spawn a child, let it load, record the host's free memory (`vm_stat` free + inactive pages) before spawn and 5 s after a clean exit, and again after SIGKILL; pid gone check; (c) `torch_mps_allocated` and `torch_mps_driver` against the footprint at the end of one large MPS cell, to say whether `phys_footprint` includes MPS allocations (ratio). Record the Economy gate arithmetic in the JSON: `peak * 1.25 <= 3072 MB` for context 512, horizon 120 and batch 5, per backend, `true`, `false` or `"not_run"`.
- [ ] **Step 4: Spike 4a** (`spike4_protocol.py`, engine venv, fake worker only). Round trip of 1,000 `ForecastCmd`-style messages to the fake worker (p50, p99 in ms); the largest array round trip as Arrow IPC (100 samples x 120 steps x 6 channels float64 written by the worker and read by `load_worker_array`) in ms; spawn-to-ready time; orphan check: start an engine-like parent (a small script that spawns the fake worker through `WorkerProcess`), SIGKILL the parent, then check the worker pid is gone within 2 s; engine `stop()` with the fake worker mid-batch (use the `ctx` machinery as `tests/models/test_manager.py` does, with `delay_s` in `scenario.json`) finishing within 4 s of `request_stop()` with the pid dead.
- [ ] **Step 5: Run everything** (`all` permissions, temporary data folder, e.g. `QUANTORA_DATA_DIR=$(mktemp -d) QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub`), write the three JSON files, and run `cd engine && uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen pytest tests/bench -q`.
- [ ] **Step 6: Commit** `test(engine): phase 3B spike harness` (scripts and the pure-helper test) and `docs: phase 3B spike measurements` (the three JSON files). Report in your reply: for each spike section the headline numbers, which gates passed, anything not run and why. If MPS could not be used, say so.

---

### Task 3: The adapter (T2)

**Files:**
- Create: `engine/workers/kronos/quantora_kronos/{errors,mapping,adapter,__main__}.py`
- Modify: `engine/workers/protocol/quantora_protocol/messages.py` (`ForecastParams.tz: str = "UTC"` only)
- Modify: `engine/pyproject.toml` (mypy: torch-free modules checked; see below) and `Makefile` (`lint` mypy targets)
- Test: `engine/tests/models/test_kronos_mapping.py`, `engine/tests/models/test_kronos_adapter_contract.py`

**Interfaces:**
- Consumes: `quantora_kronos.pins`; `quantora_protocol.{messages,arrays,runtime}`; the M0 rulings the controller gives you in the dispatch (batching valid or not; the equity tz rule; `min_context`).
- Produces `mapping.py` (torch-free; numpy and pandas only):
  - `seed_for(run_seed: int, first_sample: int) -> int` (31-bit integer mix, deterministic, distinct for distinct `(run_seed, first_sample)` over small ranges).
  - `plan_batches(samples: int, sample_batch: int) -> list[tuple[int, int]]` (`(first_sample, count)` pairs covering `samples`, each `count <= sample_batch`).
  - `wallclock(ts_ms: np.ndarray, tz: str) -> pandas.Series` (naive datetimes in `tz`, `zoneinfo` names only).
  - `build_frame(context: np.ndarray, turnover: np.ndarray | None) -> pandas.DataFrame` (columns `open high low close`, plus `volume` when `context` has 5 columns, plus `amount` only when `turnover` is given; `amount` is never invented here: the official code derives it).
  - `check_inputs(context, timestamps, future, turnover, horizon, *, min_context) -> None` raising `AdapterError("bad_input", ...)` for: context rows above `pins.MAX_CONTEXT` (512, never truncate), rows below `min_context`, a column count other than 4 or 5, non-finite values anywhere, mismatched lengths, `len(future) != horizon`, non-increasing timestamps.
  - `classify_error(exc: BaseException, backend: str) -> tuple[str, bool]` returning `(code, retryable_on_cpu)`: a `RuntimeError`/`NotImplementedError` whose text names MPS and an unimplemented or unsupported operator gives `("mps_unsupported_op", True)`; out-of-memory text on `mps` gives `("mps_oom", True)`, on cpu `("oom", False)`; `ValueError` gives `("bad_input", False)`; `NetworkAttempt` gives `("network_attempt", False)`; everything else `("internal", False)`.
- Produces `adapter.py`: `class KronosAdapter` implementing `WorkerAdapter`, constructed as `KronosAdapter(loader=None, seeder=None, footprint=None)` where `loader(init) -> (predictor, device_name, versions_dict)`, `seeder(backend, seed)` and `footprint() -> int` default to the real implementations (lazy `import torch` inside them, never at module top), so the default suite can run the adapter with stubs. Real loader: put `pins`' `vendor` folder on `sys.path`, import `model` (`Kronos`, `KronosTokenizer`, `KronosPredictor`), check `<weights_dir>/<MODEL_REVISION>/model.safetensors` and `<weights_dir>/<TOKENIZER_REVISION>/model.safetensors` exist, `from_pretrained` on those directories, `eval()`, `KronosPredictor(model, tokenizer, device=..., max_context=512)`. Device: `mps` when requested and `torch.backends.mps.is_available()`, else `cpu` with `Fallback(from="mps", to="cpu", reason_code="mps_unavailable")` in `Ready` (build it with `Fallback.model_validate({"from": ..., "to": ..., "reason_code": ...})`). `Ready.versions = Versions(python=..., torch=..., adapter=f"quantora_kronos {ADAPTER_VERSION} kronos {CODE_COMMIT[:12]}")`; `footprint_bytes` from `proc_pid_rusage` via `ctypes` on `os.getpid()` (same struct as `quantora_engine/hardware/footprint.py`; copy the few lines, the worker cannot import the engine); `outputs="sample_paths"`.
- `__main__.py`: `from quantora_protocol.runtime import serve; serve(KronosAdapter())`.

Behaviour of `run(cmd, cancel)` (spec: design addendum section 3):
1. Read `files["context"]`, `files["timestamps"]`, `files["future"]` and optional `files["turnover"]` with `read_array(Path(cmd.out_dir) / name, Path(cmd.out_dir))`. A missing key or a bad file is `bad_input`.
2. `check_inputs(...)`.
3. For each `(first, count)` from `plan_batches(params.samples, params.sample_batch)`: if `cancel.is_set()`, emit `Cancelled(run_id, completed_samples=first)` and return. Seed with `seeder(backend, seed_for(params.seed, first))`. Draw: if the controller's ruling says batching is valid and `count > 1`, one `predictor.predict_batch([frame] * count, [x_ts] * count, [y_ts] * count, horizon, T=sampling temperature, top_k=sampling top_k, top_p=sampling top_p, sample_count=1, verbose=False)`; otherwise `count` single `predictor.predict(frame, x_ts, y_ts, horizon, T=..., top_k=..., top_p=..., sample_count=1, verbose=False)` calls, **each seeded with `seed_for(params.seed, first + i)`** (so the seeds of single draws do not depend on the batching). Stack to `[count, H, 6]` float64 in the column order `pins.OUTPUT_CHANNELS` (the official frame already has `open high low close volume amount`). A non-finite value is `AdapterError("bad_output", ..., run_id=cmd.run_id)`. Write `batch-<index>.arrow` with `write_array` into `out_dir`, emit `Batch(run_id, index, first_sample=first, count=count, file=name, ms=...)`.
4. Emit `Done(run_id, ms_total, samples)`.
5. Wrap each draw: any exception goes through `classify_error` and is re-raised as `AdapterError(code, short message, retryable=..., run_id=cmd.run_id)`. Messages never include file paths or data.
6. `sampling` params: `temperature` maps to `T`, `top_k`, `top_p` as given; `sampling` is a `dict[str, float | int]`.

`release()`: drop references, `gc.collect()`, and `torch.mps.empty_cache()` if the device was `mps` (inside the real loader's closure, via a `release_hook`).

mypy: add `workers/kronos/quantora_kronos/{errors,mapping}.py` to the `lint` mypy targets in `Makefile` and run mypy on `adapter.py` too; torch-touching code sits behind `Any` and `# type: ignore[import-not-found]` is not needed because torch is imported lazily through `importlib.import_module`. Add `[[tool.mypy.overrides]] module = ["pandas", "pandas.*"] ignore_missing_imports = true` only if mypy actually complains; say so in your report if you did.

- [ ] **Step 1: Failing tests** (`test_kronos_mapping.py`), run first and red:

```python
import numpy as np
import pytest
from quantora_protocol.runtime import AdapterError

from quantora_kronos.mapping import (
    build_frame, check_inputs, classify_error, plan_batches, seed_for, wallclock,
)


def test_seed_is_deterministic_and_distinct() -> None:
    seeds = {seed_for(7, i) for i in range(1000)}
    assert len(seeds) == 1000
    assert seed_for(7, 3) == seed_for(7, 3)
    assert seed_for(7, 3) != seed_for(8, 3)
    assert all(0 <= s < 2**31 for s in seeds)


def test_plan_batches_cover_samples() -> None:
    assert plan_batches(12, 5) == [(0, 5), (5, 5), (10, 2)]
    assert plan_batches(3, 5) == [(0, 3)]


def _ok(rows: int = 64) -> dict:
    ts = np.arange(rows, dtype=np.int64) * 60_000
    return dict(
        context=np.ones((rows, 5)), timestamps=ts, future=np.arange(1, 4, dtype=np.int64) + ts[-1],
        turnover=None, horizon=3, min_context=8,
    )


def test_513_bars_are_rejected_not_truncated() -> None:
    with pytest.raises(AdapterError) as caught:
        check_inputs(**_ok(513))
    assert caught.value.code == "bad_input"


@pytest.mark.parametrize("break_it", ["nan", "inf", "short", "flip_ts", "future_len", "columns"])
def test_bad_inputs_are_rejected(break_it: str) -> None:
    args = _ok()
    if break_it == "nan":
        args["context"][3, 1] = np.nan
    elif break_it == "inf":
        args["context"][3, 1] = np.inf
    elif break_it == "short":
        args = _ok(4)
    elif break_it == "flip_ts":
        args["timestamps"][5] = args["timestamps"][4]
    elif break_it == "future_len":
        args["horizon"] = 5
    elif break_it == "columns":
        args["context"] = np.ones((64, 3))
    with pytest.raises(AdapterError) as caught:
        check_inputs(**args)
    assert caught.value.code == "bad_input"


def test_exactly_512_is_accepted() -> None:
    check_inputs(**_ok(512))


def test_build_frame_columns() -> None:
    four = build_frame(np.ones((5, 4)), None)
    assert list(four.columns) == ["open", "high", "low", "close"]
    five = build_frame(np.ones((5, 5)), None)
    assert list(five.columns) == ["open", "high", "low", "close", "volume"]
    six = build_frame(np.ones((5, 5)), np.full(5, 3.0))
    assert list(six.columns) == ["open", "high", "low", "close", "volume", "amount"]


def test_wallclock_uses_the_zone() -> None:
    ts = np.array([1_710_000_000_000], dtype=np.int64)  # 2024-03-09 16:00 UTC
    assert wallclock(ts, "UTC").iloc[0].hour == 16
    assert wallclock(ts, "America/New_York").iloc[0].hour == 11


def test_error_classes() -> None:
    assert classify_error(RuntimeError("The operator 'aten::x' is not currently implemented for the MPS device"), "mps") == ("mps_unsupported_op", True)
    assert classify_error(RuntimeError("MPS backend out of memory"), "mps") == ("mps_oom", True)
    assert classify_error(RuntimeError("out of memory"), "cpu") == ("oom", False)
    assert classify_error(ValueError("Input DataFrame contains NaN"), "cpu") == ("bad_input", False)
    assert classify_error(KeyError("x"), "cpu") == ("internal", False)
```

Contract tests (`test_kronos_adapter_contract.py`, default suite, no torch): a stub predictor whose `predict`/`predict_batch` return a seeded `pandas.DataFrame` of shape `[H, 6]` (columns `open high low close volume amount`); `KronosAdapter(loader=stub_loader, seeder=recorder, footprint=lambda: 1)`. Tests: `load` returns a `Ready` that validates through `parse_line(dump_line(ready))`; `run` with files written by `write_array` emits `Batch` and `Done` lines (capture `sys.stdout`) that all validate through `parse_line`; the arrays read back have shape `[count, H, 6]` float64; the seeds passed to `seeder` for single draws are `seed_for(seed, first + i)`, independent of `sample_batch` (run with batch 1 and 5, assert the same list of seeds); cancel set before the second batch gives `Cancelled(completed_samples=<first of that batch>)`; a stub that returns a NaN gives `AdapterError` code `bad_output`; a stub raising an MPS-unimplemented `RuntimeError` on backend `mps` gives code `mps_unsupported_op` with `retryable=True`; `load` with `init.backend == "mps"` and a loader that reports unavailable MPS puts `Fallback` `{from: mps, to: cpu, reason_code: mps_unavailable}` into `Ready`; a context of 513 bars is `bad_input` before the predictor is touched (the stub records zero calls); the adapter module does not import torch at import time (`subprocess` check: `import quantora_kronos.adapter, sys; assert 'torch' not in sys.modules`); `quantora_kronos.pins` equals the catalog (revisions, code commit, channels) via `CATALOG["kronos-base"]`.

- [ ] **Step 2: Run red**, then **Step 3: implement** `errors.py` (re-export `AdapterError`, `NetworkAttempt` for convenience), `mapping.py`, `adapter.py`, `__main__.py`, the `tz` field. Add a test in `tests/models/test_protocol.py` style that `ForecastParams` defaults `tz` to `"UTC"` and rejects unknown fields.
- [ ] **Step 4: Run green**: `cd engine && uv run --frozen pytest tests/models -q`; and `uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen mypy quantora_engine workers/protocol/quantora_protocol ../engine/workers/kronos/quantora_kronos` (adjust paths for the targets you added).
- [ ] **Step 5: Smoke the real worker by hand** (not a committed test; `all` permissions, weights from the cache, temporary data folder): create `<tmp>/models/kronos-base/<revision>/` symlinks to the cached snapshots' two files per repo, start `engine/workers/kronos/.venv/bin/python -m quantora_kronos` with the 3A environment allowlist, send `init` for backend `cpu`, then one `forecast` (context 64 random-walk bars, horizon 4, 3 samples, `sample_batch 2`, seed 7) over files written with `write_array`; confirm `ready`, two `batch` lines and `done` on stdout, valid finite arrays, and clean exit after `unload`. Report the commands and the output. Repeat once with backend `mps` (`all` permissions) and report the device.
- [ ] **Step 6: Commit** `feat(engine): official Kronos worker adapter` (adapter, mapping, tests, protocol `tz`, Makefile).

---

### Task 4: Engine side: make kronos-base runnable (T3)

**Files:**
- Modify: `engine/quantora_engine/models/{catalog,registry,manager,inputs,contract,task}.py`
- Modify: `engine/quantora_engine/models/sizing.py` (only the values the controller gives you from M0: `SAMPLE_BATCH`, constants it names)
- Test: `engine/tests/models/test_kronos_inputs.py`, `engine/tests/models/test_kronos_manager.py`, extend `engine/tests/models/test_manager.py` (the Kronos no-worker test changes)

**Interfaces:**
- Consumes the controller's M0 rulings (dispatched with the task): equity `tz`, `min_context`, per-profile `SAMPLE_BATCH`, batching valid or not.
- Produces:
  - `registry.worker_command(spec: ModelSpec) -> tuple[Path, list[str]]`: `worker == "fake"` gives `(Path(sys.executable), ["-m", "quantora_protocol.fake"])`; `worker == "kronos"` gives `(worker_root("kronos") / ".venv" / "bin" / "python", ["-m", "quantora_kronos"])`; anything else raises `ModelError("models.no_worker", ...)`. `registry.require_environment(spec)` raises `ModelError("models.env_missing", "The Kronos environment is not set up.", "Run `make setup-models` in a terminal, then load again.", status=409)` when `environment_ready` is false for a non-fake worker.
  - `manager.load` and `manager._spawn` use these instead of the hard-coded `spec.worker != "fake"` checks and the fixed `-m quantora_protocol.fake`. Order of checks in `load`: unknown model, no worker, files (`models.not_installed`), environment (`models.env_missing`). The fake path behaves exactly as before.
  - `catalog`: kronos-base `worker="kronos"`, `min_context` from M0, `peak_mb` only if the controller gives a measured value (otherwise leave 902 and the ruling says so).
  - `models/inputs.py`:
    - `ModelInput` gains (all with defaults so 3A code still constructs it): `turnover: np.ndarray | None = None`, `turnover_kind: Literal["measured", "derived_by_model", "none"] = "none"`, `tz: str = "UTC"`, `volume_scope: str = "unknown"`, `source: str = ""`, `first_ts: int | None = None`, `last_ts: int | None = None`, `flagged_counts: dict[str, int] = field(default_factory=dict)`.
    - `load_context(ectx: EngineContext, request: ForecastRequest, spec: ModelSpec) -> ModelInput` (blocking; the caller uses `asyncio.to_thread`): resolve the dataset (source from the request, else `CoverageRepo(db).primary_source(instrument_id, tf)`; the coverage row gives `volume_scope` and `turnover_kind`; no dataset gives `models.not_enough_bars`); `as_of` is the request's or the newest stored bar's open time (`SELECT max(ts)` through `read_bars(limit=1)`); read the context with `read_bars(db, instrument_id, tf, source, before=as_of + 1, limit=request.context_bars, sessions=request.sessions, adjust=request.adjust)` and `flag_page(...)`; fewer rows than `min_context` is `models.not_enough_bars` naming how many bars exist; fewer than `request.context_bars` is `models.not_enough_bars` too (never padded, never shortened silently); flagged counts by kind from the bit masks in `data/flags.py`; then the volume rule (below), the turnover rule, `tz`, and `ts_future` from `future_opens`.
    - Volume rule: `volume="omit"` or any context bar with `MISSING_VOLUME_BIT` gives OHLC only (`[N,4]`), `volume_used=False`, the reason string, `missing_volume_bars` counted; otherwise OHLCV `[N,5]` with the measured volume. Turnover is sent (`turnover` array, `turnover_kind="measured"`) only when the coverage `turnover_kind` is measured and volume is used and no bar's turnover is null; volume used without turnover gives `turnover_kind="derived_by_model"`; no volume gives `"none"`. The stored zero of a missing-volume bar is never sent as a value.
    - `future_opens(tf: str, market: Literal["crypto", "equity"], last_ts: int, horizon: int, sessions: Literal["regular", "all"]) -> np.ndarray` (int64 epoch ms, blocking, called inside `load_context`): crypto and fixed-width timeframes step by `bar_end_ms(open, tf)` (month-aware for 1M); equity 1m to 30m use `SessionCalendar.get().expected_bar_opens(tf, last_ts + 1, end, sessions)` over a window extended (in 30-day steps, at most 400 days) until `horizon` opens exist; equity 1h and 4h take the future regular 30m opens and bucket each at `09:30 NY + k * length` (distinct bucket starts, ascending) exactly as `data/derive.py` does; equity 1D is 00:00 America/New_York of each following session day (`SessionCalendar.is_session_day`); equity 1W and 1M are 00:00 New York stepped by 7 days and by calendar month from the last bar's New York date. If `horizon` opens cannot be found within the window, raise `ModelError("models.horizon_beyond_calendar", ...)`. A dataset is "equity" when its instrument's asset class is not crypto: use the same field `data/instruments.py` and the sync code use to choose calendars (read it first).
  - `models/contract.py` `ForecastEvidence` gains (all defaulted): `tz: str = "UTC"`, `turnover_kind: Literal["measured","derived_by_model","none"] = "none"`, `versions: dict[str, str] = {}`, `device: str = ""`, `sample_batches: list[int] = []`, `first_bar_ts: int | None = None`, `last_bar_ts: int | None = None`, `flagged_counts: dict[str, int]` (exists), `weights_revisions: dict[str, str] = {}`, `code_commit: str | None = None`. `volume_scope` now comes from the coverage row.
  - `manager`: keep `forecast(request, values, channels, *, run_lease=None)` working for the fake tests by building a `ModelInput` with `prepare_input` and delegating to a new `forecast_input(request, built, channels, *, run_lease=None) -> ForecastResult`. `ForecastResult` gains `timings: dict[str, float]` (`load_ms` or null when warm, `forecast_ms`, `per_batch_ms` list) and `peak_footprint_mb: int | None = None` (T5 fills it). `_write_run` writes `turnover.arrow` and the `files` mapping includes `"turnover"` only when present; the context file has 4 or 5 columns. `ForecastParams(tz=built.tz)`. The evidence is filled from `Ready` (versions, device) kept on the slot, the spec's code commit and weights revisions, and the batches actually used.
  - `task.py`: `forecast_handler` uses the stash when `params` has `"key"`, otherwise `built = await asyncio.to_thread(load_context, ectx, request, spec)` then `ectx.models.forecast_input(...)`. Add `submit_forecast_request(ectx, request) -> str` (queues `forecast_run` with `{"request": request.model_dump()}`; no public route).

- [ ] **Step 1: Failing tests.** `test_kronos_inputs.py` (real DuckDB in a tmp dir through the `ctx` fixture; seed bars with `merge_bars` the way `tests/analysis` does, flags with `record_issues`): no look-ahead (alter every bar after `as_of`, `context_hash` and the context arrays unchanged; bars after `as_of` are never returned); fewer bars than asked is `models.not_enough_bars` and nothing is padded; flagged bars are passed as stored and counted by kind (gap, zero_volume, outlier, ohlc_invalid, revised); volume rule (all measured: 5 columns and `volume_used`; one `missing_volume` bar: 4 columns, reason names the count, the stored zero not sent; `omit` forces 4 columns); turnover rule (crypto source with measured turnover: sent and `measured`; equity: not sent and `derived_by_model`; no volume: `none`); future timestamps: crypto 1m, crypto 1M (month-aware, crossing a year end), equity 30m across a weekend and a holiday and an early close day (use 2024-11-29 early close and 2024-11-28 holiday), equity 1h and 4h (bucket starts 09:30, 10:30 ... and 09:30, 13:30), equity 1D skipping a weekend and a holiday at 00:00 America/New_York, 1W and 1M stepping; `models.horizon_beyond_calendar` when the calendar cannot cover the horizon (use a monkeypatched calendar); `tz` is `UTC` for crypto and the controller's value for equity; everything runs off the event loop (assert `load_context` is only ever called through `to_thread` in the task handler by running the handler under `asyncio` and checking the thread name inside a wrapper).
  `test_kronos_manager.py` (fake worker with `worker="fake"` where the real one is not needed, and `monkeypatch` of `registry.environment_ready`): `load("kronos-base")` with weights pinned but no environment is `models.env_missing` (409); with a missing worker module it stays `models.no_worker`; `worker_command` for kronos points at `workers/kronos/.venv/bin/python` with `-m quantora_kronos`; the fake's `files` mapping has `turnover` only when the input has it and `context` has 4 or 5 columns (read from the fake scenario recorder or by adding the file list to the fake's `init.json`-style recorder; keep the fake change minimal and test-only); evidence carries versions and device from `Ready`, `tz`, `turnover_kind`, `sample_batches`, `code_commit`, `weights_revisions`, `first_bar_ts` and `last_bar_ts`; `forecast_run` through the queue with a request that reads the store (`submit_forecast_request`) completes with a result in the sink and leaves the leases at zero; every string in evidence (`caveats`, `volume_reason`) and every new error message passes `forbidden_forecast_words(...) == []`.
  Update `test_kronos_base_load_says_no_worker` in `tests/models/test_manager.py`: the kronos entry now answers `models.env_missing` when the environment is absent (monkeypatch `environment_ready` to false) and the test is renamed accordingly.
- [ ] **Step 2: Run red** (`cd engine && uv run --frozen pytest tests/models/test_kronos_inputs.py tests/models/test_kronos_manager.py -q`), **Step 3: implement**, **Step 4: run green** plus `uv run --frozen pytest tests/models tests/api -q`, ruff and mypy (`mypy quantora_engine workers/protocol/quantora_protocol`).
- [ ] **Step 5: Commits**: `feat(engine): store-backed forecast input and Kronos evidence` (inputs, contract, task, tests) and `feat(engine): run kronos-base through its own worker` (registry, manager, catalog, tests). If the controller gave measured `peak_mb`, a third data-only commit `chore(engine): kronos peak footprint from M0` that cites the JSON path in the body.

---

### Task 5: Real-model tests and the cancel spike (T4)

**Files:**
- Create: `engine/tests/models/real/__init__.py`, `engine/tests/models/real/conftest.py`, `engine/tests/models/real/test_kronos_real.py`, `engine/tests/models/real/force_mps_fail_worker.py`
- Create: `engine/bench/phase3b/spike4_real.py`, result `engine/bench/results/phase3b/spike4b_cancel.json`
- Modify: `docs/VERIFICATION.md` only to add the network-monitor owner check line (full owner section is Task 7)

**Interfaces:**
- Consumes: Task 3 and Task 4 results (`ctx`, `ModelManager.forecast_input`, `load_context`, `registry.worker_command`).
- Produces `conftest.py` fixtures: `kronos_weights` (session scope; finds `models--NeoQuasar--Kronos-base/snapshots/<rev>/` and `models--NeoQuasar--Kronos-Tokenizer-base/snapshots/<rev>/` under `QUANTORA_HF_CACHE`, else `$HF_HOME/hub`, else `~/.cache/huggingface/hub`; **skips with a message** that names the variable when missing; also skips with `make setup-models` guidance when `registry.environment_ready("kronos")` is false), and `kronos_ctx` (the `ctx` fixture with symlinks created at `<data>/models/kronos-base/<revision>/<file>` for the four pinned files; `matching()` hashes through the symlink so the pin is still verified).

All tests in this task are marked `@pytest.mark.model` (module-level `pytestmark`). They spawn the real worker as a subprocess through `ModelManager`, in a temporary data folder, and use a small fixture window: 128 seeded random-walk OHLCV bars written with `merge_bars` as a crypto dataset (`binance`, 1h) so `load_context` runs for real, horizon 4, samples 3.

- [ ] **Step 1: Write the tests** (they cannot go red-then-green without weights; confirm they skip cleanly without the cache and collect without error: `uv run --frozen pytest tests/models/real -q -m model` with `QUANTORA_HF_CACHE=/nonexistent` must report skips, not errors):
  - `test_round_trip_cpu`: `load("kronos-base", "cpu")` reaches `ready` with `backend == "cpu"`; one forecast returns `values.shape == (3, 4, 6)`, finite; evidence `model_forecast`, `versions` has torch and adapter, `volume_used`, `tz`, `calibrated` false; `unload` returns the state to `installed` and the model lease to zero.
  - `test_cpu_reproducible_with_seed`: two forecasts with `seed=7` in two **fresh worker processes** (unload between) give identical arrays and identical context hash; a run with no seed twice differs (the seed is recorded in the evidence).
  - `test_mps_and_cpu_differ_but_both_finite`: if MPS is available (`torch` is not importable here, so ask the worker: load with `backend="auto"` and read `status["backend"]`; skip if it came back `cpu`), run the same request on `auto` and on `cpu`, record `max_abs_diff` into `engine/bench/results/phase3b/mps_vs_cpu.json` only when `QUANTORA_RECORD_RESULTS=1`, and assert only finiteness and shape (**not equality**).
  - `test_forced_mps_failure_falls_back`: monkeypatch `registry.worker_command` to run `force_mps_fail_worker.py` with the worker interpreter; that script imports `quantora_kronos.adapter` and `quantora_protocol.runtime`, wraps `KronosAdapter.run` so that when `init.backend == "mps"` it raises `AdapterError("mps_unsupported_op", "This op is not supported on MPS.", retryable=True, run_id=cmd.run_id)` before drawing, then calls `serve(adapter)`. Expect: the forecast completes on CPU, `evidence.fallback` is `{from: mps, to: cpu, reason_code: mps_unsupported_op, after_samples: 0}`, `evidence.backend_used == "cpu"`, and a later `load` in the same session starts on CPU (sticky).
  - `test_cancel_at_a_batch_boundary`: horizon 120, samples 6, `sample_batch 1`, cancel (`ctx.models.request_cancel`) after the first `batch` message is observed (poll `ctx.bus` or the slot); expect `ModelError` code `models.cancelled`, the worker alive and idle afterwards (`ready`), and a following forecast works without reload. The batch count completed before the cancel is at most one more than at the request.
  - `test_memory_returns_after_unload`: with the pid from `ctx.models` slot (expose `ModelManager.worker_pid(model_id) -> int | None`), after `unload` the pid no longer exists (`os.kill(pid, 0)` raises) within 2 s, `phys_footprint(pid)` is `None`, and the engine process's own footprint grew by no more than 100 MB from before the load (engine footprint unchanged within that margin).
  - `test_no_network_during_inference`: with a socket guard applied in the **engine test process** that fails the test on any non-loopback `connect` during load and run; and in the worker, the runtime's own guard is already installed; run a forecast and assert none happened. Additionally run the worker once with a forced `socket.create_connection(("8.8.8.8", 53))` via a variant of the wrapper script and assert the run fails with `network_attempt` (the guard works inside the real worker process).
  - `test_real_adapter_messages_validate`: drive the real worker through `WorkerProcess` directly (`handshake`, `exchange(ForecastCmd)`), and assert every message object it returns is one of the protocol's models (they are parsed by `parse_line` already) and the `Ready.footprint_bytes > 0`.
  - `test_shutdown_while_a_real_run_is_active`: start a long run (horizon 120, samples 20), call `ctx.request_stop()` then `await ctx.stop()`, and assert the worker pid is dead and the total from `request_stop()` to `stop()` returning is under 4 s.
- [ ] **Step 2: Spike 4b** `spike4_real.py` (engine venv; real worker through `WorkerProcess` and the manager; temporary data folder; `all` permissions): cancel acknowledgement latency (time from `Cancel` to the `Cancelled` message) at horizons 1, 48 and 120 with `sample_batch 1` and with the largest batch the controller names, cancel requested at ten random moments inside the run (seeded random delays), report min, median and max in ms; orphan behaviour: start the manager in a child Python process, load the real worker, SIGKILL the child process, report whether the worker pid is gone within 2 s and how long it took; worker `phys_footprint` after load. Write `engine/bench/results/phase3b/spike4b_cancel.json` with machine info; if weights or MPS are missing write `"status": "not_run"` and the owner command.
- [ ] **Step 3: Run the real tests** (`all` permissions): `cd engine && QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub uv run --frozen pytest -m model tests/models/real -q`. Paste the summary line in your report. Then run `uv run --frozen pytest -q` (default suite) and ruff and mypy. Do not claim a pass for a test that skipped.
- [ ] **Step 4: docs/VERIFICATION.md**: add one owner check line: while a forecast runs, `lsof -a -i -P -n -p <worker pid>` (and `nettop -p <pid> -L 1`) shows no non-loopback socket. (Task 7 writes the rest.)
- [ ] **Step 5: Commits**: `test(engine): real Kronos worker tests (model marker)` (tests, wrapper, `worker_pid`) and `docs: phase 3B cancel and orphan measurements` (the JSON and the VERIFICATION line).

---

### Task 6: Kronos sizing and pressure behaviour (T5)

**Files:**
- Modify: `engine/quantora_engine/models/{sizing,manager,catalog}.py`
- Test: `engine/tests/models/test_kronos_sizing.py`

**Interfaces:**
- Consumes the controller's M0 numbers (dispatched with the task): `peak_mb` per backend at the largest measured cell, per-profile `SAMPLE_BATCH`, cancel grace and batch deadline if spike 3g/4b replaced them, which cells passed the Economy gate.
- Produces in `sizing.py`: `residency_mb(peak_mb: int) -> int` (`ceil(peak_mb * RESIDENCY_SAFETY)`, the only place the factor is applied); updated constants with a comment citing the JSON path for each value that M0 replaced; for any value M0 did not measure, the provisional value stays with the comment `# provisional (R8), not measured in 3B`.
- `manager._spawn` uses `residency_mb(spec.peak_mb)` (replacing the inline `math.ceil(... * RESIDENCY_SAFETY)`); `ForecastResult.peak_footprint_mb` is filled by a small poller in `_draw` (every 250 ms while the run is in flight, `asyncio.to_thread(phys_footprint, pid)`, cancelled in `finally`), and the max is written to `model_backend_stats.last_peak_mb` through `_remember`.

- [ ] **Step 1: Failing tests** (`test_kronos_sizing.py`, fake worker with a spec whose `peak_mb` equals the measured Kronos peak the controller gave you, named `MEASURED_PEAK_MB` at the top of the test file with a comment citing the JSON): residency lease equals `residency_mb(MEASURED_PEAK_MB)` and is released on unload; Economy fits (`residency_mb <= 3072`) only if the controller says the cell passed, otherwise the test asserts the **documented** behaviour for the measured number (over-budget request refused with the plain 422-style message, no silent reduction); Economy has one slot, unloads as soon as nothing is pending, and does not unload between two already-submitted requests for the same model; default samples per profile are 10, 20, 50 and `sample_batch` is the ruled value; Elevated halves the sample batch (minimum 1) and `SAMPLE_REDUCED_NOTE` appears only if a batch really ran reduced; Critical holds before load (request `queued`, no process started) and holds a running run at the next batch boundary (the note "held" appears only then); idle-unload timers per profile (0, 120, 600 s) using the fake clock pattern from `test_manager.py`; the poller records a nonzero `peak_footprint_mb` for a fake run and `last_peak_mb` in the stats row; shutdown with a run active: `kill_all()` then `reap_all()` within 0.2 s and the pid dead (fake worker with `delay_s`); `residency_mb` is the only expression of the 1.25 factor (`grep`-style test: no other file under `quantora_engine/` contains `RESIDENCY_SAFETY` or `1.25` in a model-sizing expression except `sizing.py` and its imports).
- [ ] **Step 2: Run red, implement, run green**: `cd engine && uv run --frozen pytest tests/models tests/resources -q`, ruff, mypy.
- [ ] **Step 3: Commit** `feat(engine): kronos residency sizing and run footprint` (and `chore(engine): sizing constants from M0` if the data-only change is separate).

---

### Task 7: Docs and owner checks (T6)

**Files:**
- Modify: `docs/MODEL_LIFECYCLE.md`, `docs/DATA.md`, `docs/HARDWARE.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/VERIFICATION.md`, `docs/PROGRESS.md`, `docs/DEPENDENCIES.md`, `CLAUDE.md` (status line only)

Write only facts that were measured (cite the JSON path and the commit) or that the binding documents already state. The controller dispatches the exact measured numbers and the rulings. Do not invent timings. Name the machine for every number (Apple M3 Pro, 18 GB, macOS version from the JSON). Say plainly that this is not a 16 GB machine and that the 16 GB claim stays budget-argued, the real 16 GB run an owner check.

- [ ] **Step 1: `docs/MODEL_LIFECYCLE.md`**: replace the 3A line "Kronos-base has no runner until plan 3B" with the Kronos facts at the pin (official code, vendored commit, hash pin, weights revisions, 512-bar limit and the official code's silent truncation, `sample_count` averaging and how the adapter draws single samples, the batching ruling, seed behaviour including the MPS finding, device and fallback, load time, release).
- [ ] **Step 2: `docs/DATA.md`**: the volume and timestamp semantics found in M0 (what omitting volume does to price samples, the `amount` derivation, wall-clock rule for equities and crypto, DST), the turnover disclosure (`measured`, `derived_by_model`, `none`), the future-timestamp rules including the 1W and 1M approximation.
- [ ] **Step 3: `docs/HARDWARE.md`**: the measured table (CPU versus MPS, import and load time, peak footprint per cell, per-sample time and the `t = a + b*H` fit, the horizon 120 cell, memory after exit, the MPS-in-footprint ratio), with the Economy gate stated per cell: passed, failed or not run.
- [ ] **Step 4: `docs/KNOWN_LIMITATIONS.md`**: price and volume forecast limits (volume forecasts are not meaningful when volume was omitted), CPU and MPS not bit-identical, backends never observed (anything M0 could not run), reproducibility scope (what the seed guarantees and for which backend and batch partition), a held run keeps its model resident, a worker environment is made outside the gateway, historical forecasts see revised bars, 1W and 1M equity future labels are calendar-stepped, the context window is 512 bars.
- [ ] **Step 5: `docs/VERIFICATION.md`**: owner checks: run `make setup-models`; `cd engine && QUANTORA_HF_CACHE=<hub dir> uv run pytest -m model -q`; an MPS check (`load` with `auto` and read the backend; compare with `cpu`); the network monitor check (`lsof`/`nettop` on the worker, a line already added in Task 5); memory returned after unload (`footprint` of the pid is gone); the real 16 GB Economy run for horizon 120; `make e2e` note (skipped when port 1420 is in use).
- [ ] **Step 6: `docs/PROGRESS.md`** (3B row), **`docs/DEPENDENCIES.md`** (torch and the worker pins, vendored Kronos tree and licence, the rationale for each pin), **`CLAUDE.md`** (one line in Status: Phase 3B done on its branch, pending the owner's merge).
- [ ] **Step 7: Run** `cd engine && uv run --frozen pytest tests/models -q` (nothing in code changed; this checks the docs did not break a docs-reading test) and `git diff --stat`. **Commit** `docs: phase 3B Kronos adapter, measurements and owner checks`.

---

## Self-review of this plan against the addendum

- Spec coverage: T1 (Task 1), M0 spikes 3, 2, 4a (Task 2), 4b (Task 5), T2 (Task 3), T3 (Task 4), T4 (Task 5), T5 (Task 6), T6 (Task 7). The volume decision note goes to DATA.md in Task 7. The Economy gate is stated per cell in Tasks 2 and 7.
- Order differs from the handoff by D11 (T1 before M0): the spikes run in the shipped worker environment.
- Names are consistent across tasks: `worker_command`, `require_environment`, `load_context`, `future_opens`, `forecast_input`, `submit_forecast_request`, `residency_mb`, `seed_for`, `plan_batches`, `check_inputs`, `classify_error`, `ForecastParams.tz`, `ModelSpec.vendor_tree_sha256`.
