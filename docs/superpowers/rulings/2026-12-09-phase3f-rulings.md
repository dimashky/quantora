# Phase 3F rulings

Decisions made while closing Phase 3. The binding design is `docs/superpowers/specs/2026-12-07-phase3a-models-design.md` (the 3F row) and `docs/PRODUCT_SPEC.md` Phase 3. Earlier Phase 3 rulings stand.

## Benchmark

- Ruling: `peak_footprint_bytes` is the larger of the engine process and the worker pid. The engine pid does not include the child, so a budget check on the engine pid alone would report a Kronos forecast as about 130 MB. The JSON also stores `engine_peak_footprint_bytes` and `worker_peak_footprint_bytes`. — The model budget is the worker. — If the worker exits between samples, the worker peak can be low. The recorded Kronos cells ran for about 4 s and were sampled every 50 ms.

Command, from `engine/`:

```bash
uv run python bench/phase3_workload.py --profile economy --weights \
  --out bench/results/phase3f/workload_economy.json
```

`QUANTORA_HF_CACHE` was unset. The bench also looked in `/tmp/quantora-phase3a-kronos-R7t7/hf/hub` and `~/.cache/huggingface/hub`. Kronos snapshots were there. Chronos-Bolt small revision `772f3d25d38aec6d914c8949dab4462e2d46f5d8` was not. `environment_ready("chronos")` was true. The cell is `skipped_no_weights`. Nothing was downloaded.

Owner command when the snapshot is already on disk:

```bash
cd engine && QUANTORA_HF_CACHE=<hub dir> HF_HUB_OFFLINE=1 \
  uv run python bench/phase3_workload.py --profile economy --weights \
  --out bench/results/phase3f/workload_economy.json
```

Recorded Kronos cells, context 256, horizon 12, one sample: CPU worker peak 657278344 bytes, wall 4.0069 s, status latency 0.001 s; MPS worker peak 983238480 bytes, wall 3.8357 s, status latency 0.001 s. Both backends were the `backend_used` on the stored forecast. No worker pid remained.

## Ballast

- Ruling: the ballast run does not repeat the weight cells. Pressure level was 1 (`kern.memorystatus_vm_pressure_level`) before the hold. Holding 2 GB and then loading Kronos on this 18 GB Mac is a different experiment from the approximated-16 GB label. — The plan's ballast command is the bench with `--ballast-gb 2`. — A Kronos peak under ballast is not in the file.

```bash
cd engine && uv run python bench/phase3_workload.py --profile economy \
  --ballast-gb 2 --out bench/results/phase3f/workload_economy_ballast.json
```

`approximated_16gb` is true. `ballast_gb` is 2. The hold is inside the engine process, so the peaks include it: 2270284464 and 2270825136 bytes. This is not a 16 GB measurement.

## Fix wave

- Ruling: the review named no product defect to fix (stalled status, a leaked pid, a dead worker as `engine.internal`, or a wrong number). `make lint` was already failing at `4360c89` because `app/src/screens/Models/Models.test.tsx` exceeded Prettier's print width on one call. That line is wrapped. No behavior change.
