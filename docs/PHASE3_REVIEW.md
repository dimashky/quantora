# Phase 3 review (3A to 3F)

This is a whole-of-Phase-3 review against `docs/PRODUCT_SPEC.md` Phase 3 (the completion criteria), §5.2, §5.3, §8.4, §8.5, and §11.1 to §11.4. It was written from the code and the bench JSON on `feat/phase3f-close` at `37a50e1`. Measurements are in [HARDWARE.md](HARDWARE.md). Owner checks stay in [VERIFICATION.md](VERIFICATION.md).

How to read the status column:

- **done** means the bullet is shipped and, where it is a measurement, a file holds the number.
- **partly** means part of the bullet is covered and the line says what is missing.
- **deferred** means a later phase, or a line this phase named and left.

## Summary

- The platform, official Kronos-base, four numpy baselines, stored forecasts, walk-forward evaluation, Chronos-Bolt small, the Forecast Lab, the Models screen, and the off-by-default chart overlay are on this branch's history. TimesFM was measured and not shipped. `SAMPLE_BATCH` is 1 on every profile.
- A forecast posted through the engine stayed responsive. On the recorded Economy run, `GET /system/status` returned in 0.001 s while Kronos ran for 4.0069 s (CPU) and 3.8357 s (MPS). No worker pid remained after either cell. `engine/bench/results/phase3f/workload_economy.json`.
- A worker that closes its output becomes a failed task with the worker's message. `WorkerFailure` ("The worker closed its output.", code `models.worker_protocol`) is raised in `engine/quantora_engine/models/worker.py`. `forecast` turns that into `ModelError` (`engine/quantora_engine/models/manager.py`). The queue stores `EngineError` as a failed task (`engine/quantora_engine/tasks/queue.py`). It does not become `engine.internal`, and the task does not stay `running`.
- The 16 GB claim is still a budget argument plus one approximated ballast run on this 18 GB Mac (19327352832 bytes). A real 16 GB machine was not measured. That stays an owner check.
- The honesty scan is `forbidden_forecast_words` over `app/src/screens/forecastCopy.ts` and the engine contract. Walks stay uncalibrated. Two models on one chart carry the agreement sentence.

Fix wave: none of the in-scope defects (a wrong documented number, a stalled status request, a leaked worker pid, a dead worker reported as `engine.internal`) is present. Rows marked partly or deferred are not fixes.

## (a) Completion criteria

| Criterion | Status | Pointer |
|---|---|---|
| Official Kronos runs on the development Mac | partly | CPU and MPS cells in `workload_economy.json`, context 256, horizon 12, one sample. The machine is an 18 GB M3 Pro, not the spec's 24 GB tier, and not 16 GB. |
| MPS when the device supports it | done | The same file, second Kronos cell, `backend` `mps`. |
| CPU fallback | done | First Kronos cell, `backend` `cpu`. A failed MPS load retries on CPU and records the fallback (`manager.py`). |
| Load and unload independently | done | `POST /models/{id}/load` and `/unload`. The bench left `worker_pids_after` empty. |
| One model resident at a time for a run | done | One lane in `manager.py`. Economy resident slots: 1 (`resources/profiles.py`). |
| Compare a forecast with later closes | done | Outcomes are joined at read time (`store/forecasts.py`). The Lab walk shows mae, rmse, and coverage. |
| Uncertainty is visible | done | Sample paths: lowest, median, and highest close. Quantiles: 0.1, 0.5, 0.9. `app/src/screens/ForecastLab/`. |
| Performance can be measured | partly | Spikes plus the product-path bench. Not a grid across asset classes or regimes. |
| Price and volume limits are documented | done | [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md), [DATA.md](DATA.md). |
| A run does not freeze the app | done | Status latency 0.001 s against a 4 s Kronos wall in the product-path JSON. |
| Memory pressure is handled | done | Elevated and critical unload idle models. Critical admits no new load (`manager.py` `on_pressure`). A run already held keeps its model. |
| 16 GB is benchmarked | partly | Budget from `spike2_memory.json`. Ballast file `workload_economy_ballast.json` is `approximated_16gb` true on this 18 GB Mac. Real 16 GB is an owner check. |
| No unofficial Kronos | done | Vendored official tree, pin in `catalog.py`. |

## (b) §5.2 Official Kronos

| Bullet | Status | Pointer |
|---|---|---|
| Official implementation, pinned weights | done | `catalog.py`, `engine/workers/kronos/vendor/` |
| MPS preferred, CPU fallback | done | Bench cells above. Fallback is recorded on the result. |
| CPU and MPS benchmarked | done | Phase 3B grid in [HARDWARE.md](HARDWARE.md) and the two product-path cells. |
| Runtime memory measured | done | Worker peaks 657278344 bytes (CPU) and 983238480 bytes (MPS) at context 256, horizon 12, one sample. The context 512 horizon 120 grid is the Phase 3B table. |
| Configurable batch, sequential samples | done | `SAMPLE_BATCH` is 1. Samples are drawn one at a time. |
| Stored configuration | done | The forecast row keeps the request, revision, weights hash, and backend. |
| Load on demand, release after | done | Economy idle unload is immediate. |
| Common interface | done | `ForecastRequest` / `ForecastResult`. Baselines and both workers use it. |
| Forecast candles | partly | The Lab draws a close band (lowest, median, highest) for sample paths, not OHLC candles. Chronos draws no candles. |
| Several paths, median, range | done | Lab chart. |
| Historical forecast against outcomes | done | Joined closes and the walk. |
| Uncertainty visible, not as a probability | done | Copy in `forecastCopy.ts`. `calibrated` stays false. |
| Forecasted volume | partly | Kronos can emit volume. The Lab chart uses the close. Omitted volume is documented as not measured. |
| Kronos-small and Kronos-mini | deferred | Named out of this phase. |
| Silent substitution | done | Refused. A smaller model is not swapped in. |

## (c) §5.3 Alternative model

| Bullet | Status | Pointer |
|---|---|---|
| One official alternative | done | `chronos-bolt-small`. Quantile levels of the close. No volume. |
| TimesFM | deferred | Spike 5 measured it and did not ship it. It lost on memory and latency. |
| Compare with Kronos on one chart | done | Two selected models draw together. The agreement sentence is on screen. |

The product-path Chronos cell is `skipped_no_weights` in `workload_economy.json`. The worker environment was ready. The pinned snapshot was not in the hub caches the bench searches. Spike 5 remains the Chronos measurement. The owner command is in [VERIFICATION.md](VERIFICATION.md).

## (d) §8.4 Forecast Lab

| Bullet | Status | Pointer |
|---|---|---|
| Asset, timeframe, models | done | `LabForm.tsx` |
| Context and horizon | done | Defaults from the timeframe table, capped by the selected model. A context longer than the stored bars is not submitted. |
| Sample count | done | Starts from the profile (Economy 10) and can be edited. |
| Compare results | done | One chart, one series per model. |
| Visualize uncertainty | done | Band or quantile levels. |
| Compare with recorded closes | done | Walk, as-of in the past. Pending outcomes stay blank. |
| Compare with baselines | done | `baseline:last`, `baseline:drift`, `baseline:ma`, `baseline:seasonal`. |
| Volume's effect on a score | partly | The volume control is there when every selected model reads volume. The Lab does not score an omit-volume run against a with-volume run. |
| Hide the future at forecast time | done | Context is bars at or before `as_of`. |
| Large runs stay inside memory | done | One forecast task at a time in the form, sample batch 1, a lease per worker. |

## (e) §8.5 Model dashboard

| Bullet | Status | Pointer |
|---|---|---|
| Installed models, version, status | done | `app/src/screens/Models/index.tsx`. Revision, state, licence. |
| Capabilities | done | Outputs, channels, context cap, horizon cap, volume. |
| Backend | done | MPS or CPU. |
| Memory and load time | done | Last peak MiB and last load ms, or a dash before the first load. |
| Execution time of a forecast | partly | The bench records wall time. The screen shows load time and walk errors, not the last forecast's wall time. |
| Historical accuracy | partly | A stored walk shows mae and rmse. Directional accuracy is in `models/metrics.py` and is not on the screen. |
| Forecast calibration | deferred | Walks stay uncalibrated. There is no numeric calibration score. |
| Performance by market regime | deferred | No regime table on a forecast. |
| Model disagreements | partly | The Lab shows the agreement sentence when two forecasts are drawn. The Models screen does not. |
| Last execution date | partly | Walks are listed. The line has no timestamp. |
| States: not installed, installed, loading, ready, running, queued, unloading, failed | done | `COPY.states` and the card. |
| Kronos shows MPS or CPU | done | `backendLabel`. |

## (f) §11.1 to §11.4

| Bullet | Status | Pointer |
|---|---|---|
| Record asset, model, backend, horizon, configuration, samples, values | done | `006_forecasts.sql` and `ForecastDetail`. |
| Uncertainty stored | done | The array is paths or quantile levels. The evidence names which. |
| Actuals once available | done | Joined at read. Pending stays blank. |
| MAE, RMSE | done | `models/metrics.py`. Shown on the walk and on the Models screen. |
| Directional accuracy | partly | Computed in `metrics.py`. Not shown. |
| Interval coverage | done | Computed, and shown on the Lab walk. |
| Probability calibration | deferred | `calibrated` is false unless an evaluation id is stored, and nothing sets it true. |
| Execution time and peak memory | partly | Product-path JSON and the spikes. The screen shows the last load's peak, not every forecast's peak. |
| Baselines: last, random walk, moving average | done | `baseline:last`, `baseline:drift`, `baseline:ma`. |
| A further statistical model | partly | `baseline:seasonal` is included. ETS and ARIMA were left after spike 6. |
| A model is not preferred for being a neural net | done | No weighting. §11.5 stays deferred. |
| Kronos across assets, timeframes, horizons, contexts | partly | The platform accepts those requests. The recorded grids are the spikes and one product-path shape (context 256, horizon 12, one crypto series). |
| Across regimes and volatility | deferred | No regime split on a walk. |
| Across sample counts | partly | The Lab can change the count. The recorded Kronos cells use one sample. |
| Official variants other than base | deferred | Kronos-small and Kronos-mini. |
| With and without volume | partly | The request can omit volume, and the limitation is documented. A paired score was not recorded. |
| CPU and MPS compared | done | Correctness differs (spike 3 `f_seed`, max abs 48170.8). Speed and memory are in HARDWARE. |

## (g) Resource audit

- One forecast lane. A second model waits.
- Economy, Balanced, and Performance sample batch is 1 (`sizing.py`). The resource doc now says 1 / 1 / 1, matching that file and `spike2_memory.json`.
- Economy idle unload is immediate. The bench's Kronos pids were gone after the cell.
- Pressure unloads idle models only. A new load is refused while critical. A run that has already started keeps its worker.
- The engine package does not import torch. Worker environment variables are an allowlist, with `HF_HUB_OFFLINE=1`.

## (h) Honesty

`forbidden_forecast_words` scans the Lab, Models, and overlay sentences. The recorded strings do not tell the user to buy, sell, or treat a draw as a probability. A walk with fewer than 20 classified origins says so. Quantile rows are labelled as levels. Baseline rows are labelled as a statistical estimate.
