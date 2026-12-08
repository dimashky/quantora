# Phase 3C rulings

Decisions made while adding numpy baselines, forecast storage, and walk-forward evaluation. The design in `docs/superpowers/specs/2026-12-07-phase3a-models-design.md` wins where it differs from the handoff. Spike 6 is `engine/bench/results/phase3c/spike6_baselines.json`.

## Rulings

- Ruling: statsmodels was not imported, so smoothing and ARIMA stay out of the engine.
- Ruling: the engine ships last, drift, moving average, and seasonal naive on numpy.
- Ruling: a baseline result uses evidence kind `statistical_estimate`. A model result stays `model_forecast`. Point methods store one path. Drift draws seeded sample paths with `seed_for`.
- Ruling: seasonal length is a stated convention. Daily is 5 bars. Intraday is one session (crypto: one UTC day; equity: one regular session). It is not a discovered season.
- Ruling: walk-forward steps by the horizon. An origin whose future bars are not all stored is pending and is left out of the metrics. `calibrated` stays false. The evaluation id is stored.
- Ruling: interactive forecasts keep the last 200 rows and stop at 256 MB. Evaluations keep the last 10, and their forecast rows are deleted with them. A walk that would pass the byte cap stops with `models.history_full` and does not delete origins it already stored.
- Ruling: outcomes are read from stored bars when a forecast is fetched. They are not written on the forecast row. A later revision of those bars changes the joined outcome and does not change the stored forecast.
- Ruling: the owner command, if statsmodels is already cached, is `cd engine && uv run --with statsmodels python bench/phase3c/spike6_baselines.py`. That command is not part of `make test`.
- Ruling (review): a walk scores at most the latest 20,000 bars and records that window. Each origin and its resume cursor commit together. A resume deletes forecast rows at or after that cursor. A still-running evaluation is not pruned. Startup marks an evaluation interrupted when its walk task was left in flight.
