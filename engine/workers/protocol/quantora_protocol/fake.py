"""Deterministic stand-in for a forecasting model. Scenario knobs live in weights_dir."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from quantora_protocol import PROTOCOL_VERSION
from quantora_protocol.arrays import write_array
from quantora_protocol.guard import NetworkAttempt
from quantora_protocol.messages import (
    Batch,
    Cancelled,
    Done,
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


def _emit(message: object) -> None:
    sys.stdout.write(dump_line(message) + "\n")  # type: ignore[arg-type]
    sys.stdout.flush()


class FakeAdapter:
    def __init__(self) -> None:
        self.scenario: dict[str, Any] = {}
        self.backend = "cpu"

    def load(self, init: Init) -> Ready:
        self.scenario = _scenario(init.weights_dir)
        self.backend = init.backend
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
        if self.scenario.get("mps_unsupported") and init.backend == "mps":
            raise AdapterError(
                "mps_unsupported_op", "This op is not supported on MPS.", retryable=True
            )
        return Ready(
            protocol=PROTOCOL_VERSION,
            model_id=init.model_id,
            backend=init.backend,
            device="cpu" if init.backend == "cpu" else "mps",
            fallback=None,
            versions=Versions(python="3.12", torch="none", adapter="fake"),
            load_ms=1,
            footprint_bytes=1024,
            outputs="sample_paths",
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
        first = 0
        index = 0
        while first < params.samples:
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
        return None


def main() -> None:
    serve(FakeAdapter())


if __name__ == "__main__":
    main()
