# Dependencies and licences

Source: design §9. Engine versions below are those resolved by `uv lock` on 2026-12-02 (`engine/uv.lock` is authoritative). `pyproject.toml` lists unpinned names, and exact pins live in the lock. App-side versions are recorded below from the Task 4 scaffold.

## Engine (Python 3.12)
| Package | Resolved | Licence |
|---|---|---|
| fastapi | 0.165.0 | MIT |
| uvicorn | 0.55.0 | BSD-3-Clause |
| websockets | 17.4 | BSD-3-Clause (Task 14a: uvicorn's WebSocket implementation for `/events`; pinned exactly in `pyproject.toml`; server-side only, makes no outbound connections) |
| pydantic | 2.14.4 | MIT |
| duckdb | 2.0.1 | MIT |
| pyarrow | 26.0.1 | Apache-2.0 |
| httpx | 0.29.0 | BSD-3-Clause |
| psutil | 7.2.2 | BSD-3-Clause |
| exchange_calendars | 4.13.4 | Apache-2.0 (brings in pandas) |
| numpy | 2.5.5 | BSD-3-Clause (Phase 2A.1 Task 0: analysis kernels' arrays; already present through pandas, now a direct dependency) |

## Engine dev
| Package | Resolved | Licence |
|---|---|---|
| pytest | 9.2.0 | MIT |
| pytest-asyncio | 1.5.0 | Apache-2.0 |
| respx | 0.23.1 | BSD-3-Clause |
| hypothesis | 6.170.27 | MPL-2.0 |
| ruff | 0.17.6 | MIT |
| mypy | 2.4.1 | MIT |

## App: installed (Task 4 scaffold, 2026-12-03)
Exact versions are pinned in `app/package.json` (no ranges); `app/pnpm-lock.yaml` and `app/src-tauri/Cargo.lock` are authoritative. Toolchain: Node 22, pnpm 10.20.0, Rust 1.100.1 (rustup).

### Shell (Rust, `app/src-tauri`)
| Crate | Resolved | Licence |
|---|---|---|
| tauri | 2.13.0 | Apache-2.0 OR MIT |
| tauri-build | 2.8.0 | Apache-2.0 OR MIT |
| serde | 1.0.229 | MIT OR Apache-2.0 (Task 6, engine supervisor) |
| serde_json | 1.0.154 | MIT OR Apache-2.0 (Task 6: moved from dev to a normal dependency) |
| tokio | 1.54.1 | MIT (Task 6; features io-util, process, rt, sync, time; dev adds macros) |
| getrandom | 0.4.3 | MIT OR Apache-2.0 (Task 6: engine token) |
| hex | 0.4.3 | MIT OR Apache-2.0 (Task 6) |
| nix | 0.32.0 | MIT (Task 6: `killpg`; feature signal) |
| tempfile (dev) | 3.27.0 | MIT OR Apache-2.0 (Task 6: temp data dir for the real-engine test) |
| tauri-plugin-single-instance | 2.5.5 | Apache-2.0 OR MIT (Task 7: second launch focuses the main window; registered first) |
| tauri-plugin-dialog | 2.9.0 | Apache-2.0 OR MIT (Task 7: registered; capability grants `dialog:allow-open` and `dialog:allow-save`; brings in tauri-plugin-fs 2.8.0 (Apache-2.0 OR MIT) and rfd 0.18.0 (MIT)) |
| window-vibrancy | 0.8.1 | Apache-2.0 OR MIT (Task 7, macOS-only target dependency: `NSVisualEffectMaterial::Sidebar`) |
| tokio (Task 7) | 1.54.1 | MIT (adds the `signal` feature: SIGTERM/SIGINT quit the app through the normal shutdown; dev adds `rt-multi-thread`) |
| keyring | 3.6.3 | MIT OR Apache-2.0 (Task 8: the Alpaca key in the macOS Keychain, service `com.quantora.app`; feature `apple-native` only; brings in security-framework 2.11.1 and 3.7.0 (MIT OR Apache-2.0), security-framework-sys 2.17.0 (MIT OR Apache-2.0), core-foundation 0.9.4 (MIT OR Apache-2.0) and zeroize 1.9.2 (Apache-2.0 OR MIT)) |

### UI runtime
| Package | Pinned | Licence |
|---|---|---|
| react | 19.3.1 | MIT |
| react-dom | 19.3.1 | MIT |
| @tauri-apps/api | 2.13.0 | Apache-2.0 OR MIT (Task 10: `invoke`, `isTauri`, `listen` for `engine://state`) |
| @fontsource-variable/geist | 5.3.0 | OFL-1.1 (variable weight axis, upright only; Steady's typeface, replaced IBM Plex on 2026-12-05) |
| @radix-ui/react-dialog | 1.3.1 | MIT (Task 9: Dialog primitive) |
| @radix-ui/react-tabs | 1.2.1 | MIT (Task 9) |
| @radix-ui/react-dropdown-menu | 2.2.1 | MIT (Task 9) |
| @radix-ui/react-toggle | 1.2.1 | MIT (Task 9) |
| @radix-ui/react-tooltip | 1.4.1 | MIT (Task 9) |
| @radix-ui/react-scroll-area | 1.4.0 | MIT (Task 9; the per-primitive packages, not the `radix-ui` umbrella 1.8.1, so only these six are installed) |
| @tanstack/react-query | 5.108.4 | MIT (Task 10: engine query cache; `src/engine/queries.ts`) |
| cmdk | 1.1.1 | MIT (Task 14: command palette; `src/palette/`) |
| zustand | 5.1.0 | MIT (Task 10: `engineStatus` and live system stores) |
| lightweight-charts | 5.3.0 | Apache-2.0 (Task 14: Asset workspace chart; the TradingView attribution logo stays on, `attributionLogo: true`, which meets the licence's attribution/link requirement; brings in fancy-canvas 2.1.0, MIT) |
| @tanstack/react-virtual | 3.14.32 | MIT (Task 14: the Evidence drawer's issue list; brings in @tanstack/virtual-core 3.19.17, MIT) |

### UI dev
| Package | Pinned | Licence |
|---|---|---|
| @tauri-apps/cli | 2.13.0 | Apache-2.0 OR MIT |
| vite | 8.4.1 | MIT |
| @vitejs/plugin-react | 6.3.1 | MIT |
| typescript | 6.0.3 | Apache-2.0 (7.0.2 is out, but typescript-eslint 8.74.0 supports `<6.1.0`) |
| vitest | 5.1.2 | MIT |
| eslint | 10.16.0 | MIT |
| @eslint/js | 10.0.1 | MIT |
| typescript-eslint | 8.74.0 | MIT |
| eslint-plugin-react-hooks | 7.1.1 | MIT |
| eslint-plugin-react-refresh | 0.5.8 | MIT |
| globals | 17.15.0 | MIT |
| prettier | 3.10.1 | MIT |
| @types/react | 19.3.3 | MIT |
| @types/react-dom | 19.3.0 | MIT |
| @types/node | 22.20.7 | MIT (matches Node 22) |
| openapi-typescript | 7.13.0 | MIT (generates `src/engine/schema.d.ts`; `make typegen`) |
| @testing-library/react | 16.3.3 | MIT (Task 9: component tests) |
| @testing-library/dom | 10.4.2 | MIT (Task 9: peer of @testing-library/react) |
| @testing-library/user-event | 14.6.14 | MIT (Task 9) |
| apache-arrow | 21.2.0 | Apache-2.0 (Task 11: Arrow IPC bar decoding in a Web Worker) |
| jsdom | 31.0.1 | MIT (Task 9: per-file `// @vitest-environment jsdom`; the default stays `node`) |
| @playwright/test | 1.65.2 | Apache-2.0 (Task 13: `make e2e` smoke against the dev-web harness; brings in playwright 1.65.2 and playwright-core 1.65.2, both Apache-2.0). Browser: Chromium via `pnpm -C app exec playwright install chromium` (Chrome for Testing / chromium-headless-shell build 1255, BSD-3-Clause), cached in `~/Library/Caches/ms-playwright`, not in the repo |

The app icon set in `app/src-tauri/icons/` is a generated **placeholder** (Night square with a simple bar glyph), made with `pnpm tauri icon`.

## App: added by later tasks
Latest versions checked on 2026-12-03 for reference; each task pins its own when it adds them.

| Area | Packages | Licence |
|---|---|---|
| Shell | keyring (apple-native) | MIT/Apache-2.0 |
| UI | TanStack Virtual, cmdk | MIT/Apache-2.0 |
| Charts | lightweight-charts v5 (latest 5.3.0) | Apache-2.0 (attribution required: `attributionLogo`) |
| Dev | Playwright (installed in Task 13, see UI dev) | Apache-2.0 |

## Data terms
Alpaca market data terms (account required) and Binance API terms. Personal research use only.

## Phase 3

The engine package does not depend on torch. Kronos runs in `engine/workers/kronos/` and Chronos-Bolt runs in `engine/workers/chronos/`. `make setup-models` creates both. The engine does not import torch, transformers, huggingface_hub, safetensors, or chronos.

## Model worker (phase 3A spike)

The throwaway Kronos venv used torch 2.15.0, numpy 2.5.5, pandas 2.2.2, einops 0.8.1, huggingface_hub 0.33.1 and safetensors 0.6.2. Official code pin: `shiyu-coder/Kronos` `67b630e67f6a18c9e9be918d9b4337c960db1e9a`.

## Kronos worker (phase 3B)

Vendored tree: `engine/workers/kronos/vendor/` holds `LICENSE` and `model/` (`__init__.py`, `kronos.py`, `module.py`) only. The bytes match `shiyu-coder/Kronos` commit `67b630e67f6a18c9e9be918d9b4337c960db1e9a`. The licence file starts `MIT License` (Copyright (c) 2025 ShiYu). `vendor_tree_sha256` is `5a0704cdd708803d8fc6b518f7477d5e207a0f83fc38156c4e867de6f46ea4eb` (SHA-256 over sorted `path NUL file-sha256 NL` lines). Upstream bytes are unchanged.

Pins live in `engine/workers/kronos/pyproject.toml` and `engine/workers/kronos/uv.lock`. Python is `>=3.12,<3.13`, the same range as the engine. The lock resolved torch 2.15.0, numpy 2.5.5, pandas 2.2.2, einops 0.8.1, huggingface_hub 0.33.1, safetensors 0.6.2 and tqdm 4.67.1. `make setup-models` stamps `.venv/.quantora-lock-sha` with the lock hash `80dbd22f4a3b9d8f18b1996e4aeafcc9c6d6c40ff2f83a76730a9868cf910278`. Each version is an exact pin from the Kronos requirements file at that commit, plus what the phase 3A throwaway venv proved, so `uv sync --frozen` does not re-resolve them.

| Package | Pin | Why this pin |
|---|---|---|
| torch | 2.15.0 | Imported by `vendor/model/kronos.py` and `vendor/model/module.py`. MPS and CPU live here. The engine does not import it. |
| numpy | 2.5.5 | Imported by `vendor/model/kronos.py`. |
| pandas | 2.2.2 | Imported by `vendor/model/kronos.py`. Official `predict` takes a DataFrame. |
| einops | 0.8.1 | Imported by `vendor/model/module.py`. |
| huggingface_hub | 0.33.1 | `PyTorchModelHubMixin` in `vendor/model/kronos.py`. Loads a local snapshot directory. |
| safetensors | 0.6.2 | The catalog weight files are `model.safetensors`. On the same requirements list. The vendored modules do not import this name. |
| tqdm | 4.67.1 | `trange` in `vendor/model/kronos.py`. |
| quantora-protocol | path `../protocol`, editable | The shared stdio JSON and Arrow IPC package. One source, used by the engine and the worker. |

## Chronos worker (phase 3D)

`engine/workers/chronos/` installs `chronos-forecasting` 3.0.0. It is a pip package, not a vendored tree. The code licence is Apache-2.0 (`chronos_forecasting-3.0.0.dist-info/licenses/LICENSE`). The weights licence is Apache-2.0, read from the model card at revision `772f3d25d38aec6d914c8949dab4462e2d46f5d8`. Pins live in `engine/workers/chronos/pyproject.toml` and `engine/workers/chronos/uv.lock`. The lock hash is `9ca14e39fa36442ff16519b178603a93116085be854f4afe85a12d1928e7a658`. `make setup-models` stamps `.venv/.quantora-lock-sha` with that hash.

| Package | Pin | Why this pin |
|---|---|---|
| chronos-forecasting | 3.0.0 | `ChronosBoltPipeline` for `amazon/chronos-bolt-small`. |
| torch | 2.15.0 | The spike loaded the model with this torch. The engine does not import it. |
| transformers | 5.27.0 | Resolved with chronos-forecasting 3.0.0. |
| huggingface-hub | 2.6.0 | Local snapshot loads. Inference stays offline (`HF_HUB_OFFLINE=1`). |
| safetensors | 0.8.0 | The weight file is `model.safetensors`. |
| numpy | 2.5.5 | The quantile array written to Arrow. |
| pandas | 3.1.2 | Resolved with chronos-forecasting 3.0.0. |
| quantora-protocol | path `../protocol`, editable | The same stdio JSON and Arrow IPC package the engine uses. |
