"""Deterministic stand-in for a forecasting model. Scenario knobs live in weights_dir."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Literal

import numpy as np

from quantora_protocol import PROTOCOL_VERSION
from quantora_protocol.arrays import read_array, write_array
from quantora_protocol.guard import NetworkAttempt
from quantora_protocol.messages import (
    Batch,
    Cancelled,
    Done,
    Fallback,
    ForecastCmd,
    Init,
    Ready,
    Versions,
    dump_line,
)
from quantora_protocol.runtime import AdapterError, serve


def _scenario(weights_dir: str) -> dict[str, Any]:
    path = Path(weights_dir) / "scenario.json"
    if not path.is_file():
        return {}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def _outputs(scenario: dict[str, Any]) -> Literal["sample_paths", "quantiles"]:
    if scenario.get("quantile_levels") is not None:
        return "quantiles"
    return "sample_paths"


def _record_files(weights_dir: str, cmd: ForecastCmd) -> None:
    columns: int | None = None
    context_name = cmd.files.get("context")
    if context_name is not None:
        try:
            context = read_array(Path(cmd.out_dir) / context_name, Path(cmd.out_dir))
            columns = int(context.shape[1]) if context.ndim == 2 else 1
        except (OSError, ValueError, KeyError, RuntimeError):
            columns = None
    (Path(weights_dir) / "files.json").write_text(
        json.dumps({"files": cmd.files, "context_columns": columns, "tz": cmd.params.tz}),
        encoding="utf-8",
    )


def _emit(message: object) -> None:
    sys.stdout.write(dump_line(message) + "\n")  # type: ignore[arg-type]
    sys.stdout.flush()


class FakeAdapter:
    def __init__(self) -> None:
        self.scenario: dict[str, Any] = {}
        self.backend = "cpu"
        self.weights_dir = ""

    def load(self, init: Init) -> Ready:
        self.scenario = _scenario(init.weights_dir)
        self.backend = init.backend
        self.weights_dir = init.weights_dir
        root = Path(init.weights_dir)
        with (root / "backends.txt").open("a", encoding="utf-8") as handle:
            handle.write(init.backend + "\n")
        (root / "init.json").write_text(
            json.dumps({"backend": init.backend, "threads": init.threads}),
            encoding="utf-8",
        )
        if self.scenario.get("garbage"):
            sys.stdout.write("NOTJSON\n")
            sys.stdout.flush()
        if self.scenario.get("stderr_line"):
            sys.stderr.write(str(self.scenario["stderr_line"]) + "\n")
            sys.stderr.flush()
        if self.scenario.get("network_attempt"):
            try:
                socket.create_connection(("8.8.8.8", 53), timeout=1)
            except NetworkAttempt as exc:
                raise AdapterError("network_attempt", str(exc), retryable=False) from exc
        if self.scenario.get("hang_ready"):
            time.sleep(30)
        if self.scenario.get("mps_unsupported") and init.backend == "mps":
            raise AdapterError(
                "mps_unsupported_op", "This op is not supported on MPS.", retryable=True
            )
        device = "cpu" if init.backend == "cpu" else "mps"
        backend = init.backend
        fallback = None
        if self.scenario.get("ready_fallback") and init.backend == "mps":
            device = "cpu"
            backend = "cpu"
            fallback = Fallback.model_validate(
                {"from": "mps", "to": "cpu", "reason_code": "mps_unavailable"}
            )
        return Ready(
            protocol=PROTOCOL_VERSION,
            model_id=init.model_id,
            backend=backend,
            device=device,
            fallback=fallback,
            versions=Versions(python="3.12", torch="none", adapter="fake"),
            load_ms=1,
            footprint_bytes=1024,
            outputs=_outputs(self.scenario),
        )

    def run(self, cmd: ForecastCmd, cancel: threading.Event) -> None:
        scenario = self.scenario
        if scenario.get("giant_line"):
            sys.stdout.write("x" * (1024 * 1024 + 8) + "\n")
            sys.stdout.flush()
            return
        if scenario.get("hang"):
            while not cancel.is_set():
                time.sleep(0.02)
            if scenario.get("ignore_cancel"):
                time.sleep(30)
                return
            _emit(Cancelled(run_id=cmd.run_id, completed_samples=0))
            return
        params = cmd.params
        levels = scenario.get("quantile_levels")
        if isinstance(levels, list):
            chosen = params.quantiles if params.quantiles is not None else levels
            count = len(chosen)
            values = np.empty((count, params.horizon, 1), dtype=np.float64)
            for row, level in enumerate(chosen):
                values[row, :, 0] = float(level)
            name = "batch-0.arrow"
            write_array(Path(cmd.out_dir) / name, values)
            _emit(
                Batch(
                    run_id=cmd.run_id,
                    index=0,
                    first_sample=0,
                    count=count,
                    file=name,
                    ms=1,
                )
            )
            _emit(Done(run_id=cmd.run_id, ms_total=1, samples=count))
            if self.weights_dir:
                _record_files(self.weights_dir, cmd)
            return
        if self.weights_dir:
            with (Path(self.weights_dir) / "batches.txt").open("a", encoding="utf-8") as handle:
                handle.write(f"{params.samples},{params.sample_batch}\n")
            _record_files(self.weights_dir, cmd)
        first = 0
        index = 0
        while first < params.samples:
            if self.scenario.get("mps_error_at_batch") == index and self.backend == "mps":
                raise AdapterError(
                    "mps_unsupported_op",
                    "This op is not supported on MPS.",
                    retryable=True,
                    run_id=cmd.run_id,
                )
            if cancel.is_set() and not scenario.get("ignore_cancel"):
                _emit(Cancelled(run_id=cmd.run_id, completed_samples=first))
                return
            delay = scenario.get("delay_s")
            if isinstance(delay, (int, float)) and delay > 0:
                time.sleep(float(delay))
            if scenario.get("crash_at_batch") == index:
                os._exit(1)
            count = min(params.sample_batch, params.samples - first)
            channels = max(1, len(params.channels))
            values = np.empty((count, params.horizon, channels), dtype=np.float64)
            for row in range(count):
                for step in range(params.horizon):
                    values[row, step, :] = params.seed + (first + row) + step
            if scenario.get("non_finite"):
                values[0, 0, 0] = np.nan
            if scenario.get("short_batch") and values.shape[0] > 0:
                values = values[:-1]
            name = f"batch-{index}.arrow"
            if scenario.get("outside_path"):
                escaped = Path(cmd.out_dir).resolve().parent / "escaped.arrow"
                write_array(escaped, values)
                reported = str(escaped)
            else:
                write_array(Path(cmd.out_dir) / name, values)
                reported = name
            _emit(
                Batch(
                    run_id=cmd.run_id,
                    index=index,
                    first_sample=first,
                    count=count,
                    file=reported,
                    ms=1,
                )
            )
            first += count
            index += 1
        _emit(Done(run_id=cmd.run_id, ms_total=index, samples=params.samples))

    def release(self) -> None:
        if self.scenario.get("ignore_unload"):
            time.sleep(30)


def main() -> None:
    serve(FakeAdapter())


if __name__ == "__main__":
    main()
