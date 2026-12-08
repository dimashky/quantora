"""Chronos-Bolt worker. Torch is imported only while loading or forecasting."""

from __future__ import annotations

import gc
import importlib
import importlib.metadata as metadata
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
from quantora_protocol import PROTOCOL_VERSION
from quantora_protocol.arrays import read_array, write_array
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

from quantora_chronos.errors import AdapterError
from quantora_chronos.mapping import (
    check_horizon,
    classify_error,
    close_series,
    quantile_batch,
)
from quantora_chronos.pins import ADAPTER_VERSION, MODEL_REVISION

_SHORT = {
    "mps_unsupported_op": "This operation is not supported on MPS.",
    "mps_oom": "The GPU ran out of memory.",
    "oom": "The process ran out of memory.",
    "bad_input": "The forecast input was rejected.",
    "bad_output": "The forecast returned a non-finite value.",
    "network_attempt": "A network connection was refused.",
    "internal": "The forecast failed.",
}


def _emit(message: object) -> None:
    sys.stdout.write(dump_line(message) + "\n")  # type: ignore[arg-type]
    sys.stdout.flush()


class ChronosAdapter:
    def __init__(self) -> None:
        self._pipe: Any = None
        self._device = "cpu"
        self._trained: tuple[float, ...] = ()

    def load(self, init: Init) -> Ready:
        started = time.perf_counter()
        try:
            pipe, device, trained = self._load_pipeline(init)
        except AdapterError:
            raise
        except Exception as exc:
            code, retryable = classify_error(exc, init.backend)
            raise AdapterError(code, _SHORT[code], retryable=retryable) from exc
        self._pipe = pipe
        self._device = device
        self._trained = trained
        fallback = None
        if init.backend == "mps" and device == "cpu":
            fallback = Fallback.model_validate(
                {"from": "mps", "to": "cpu", "reason_code": "mps_unavailable"}
            )
        return Ready(
            protocol=PROTOCOL_VERSION,
            model_id=init.model_id,
            backend=device,  # type: ignore[arg-type]
            device=device,
            fallback=fallback,
            versions=Versions(
                python=platform.python_version(),
                torch=metadata.version("torch"),
                adapter=ADAPTER_VERSION,
            ),
            load_ms=int((time.perf_counter() - started) * 1000),
            footprint_bytes=0,
            outputs="quantiles",
        )

    def run(self, cmd: ForecastCmd, cancel: threading.Event) -> None:
        started = time.perf_counter()
        if self._pipe is None:
            raise AdapterError("internal", "The model is not loaded.", run_id=cmd.run_id)
        try:
            series = close_series(self._read_context(cmd))
            check_horizon(cmd.params.horizon)
        except AdapterError as exc:
            raise AdapterError(exc.code, exc.message, run_id=cmd.run_id) from exc
        if cancel.is_set():
            _emit(Cancelled(run_id=cmd.run_id, completed_samples=0))
            return
        batch_started = time.perf_counter()
        try:
            array = self._forecast(series, cmd.params.horizon, cmd.params.quantiles)
        except AdapterError as exc:
            raise AdapterError(exc.code, exc.message, run_id=cmd.run_id) from exc
        except Exception as exc:
            code, retryable = classify_error(exc, self._device)
            raise AdapterError(code, _SHORT[code], retryable=retryable, run_id=cmd.run_id) from exc
        name = "batch-0.arrow"
        write_array(Path(cmd.out_dir) / name, array)
        _emit(
            Batch(
                run_id=cmd.run_id,
                index=0,
                first_sample=0,
                count=int(array.shape[0]),
                file=name,
                ms=int((time.perf_counter() - batch_started) * 1000),
            )
        )
        _emit(
            Done(
                run_id=cmd.run_id,
                ms_total=int((time.perf_counter() - started) * 1000),
                samples=int(array.shape[0]),
            )
        )

    def release(self) -> None:
        self._pipe = None
        gc.collect()

    def _read_context(self, cmd: ForecastCmd) -> np.ndarray:
        out = Path(cmd.out_dir)
        name = cmd.files.get("context")
        if name is None:
            raise AdapterError("bad_input", "The forecast files could not be read.")
        try:
            return read_array(out / name, out)
        except Exception as exc:
            raise AdapterError("bad_input", "The forecast files could not be read.") from exc

    def _forecast(
        self, series: np.ndarray, horizon: int, requested: list[float] | None
    ) -> np.ndarray:
        torch: Any = importlib.import_module("torch")
        tensor = torch.tensor(series, dtype=torch.float32, device=self._device).unsqueeze(0)
        # One pass. limit_prediction_length stops Chronos appending its own quantiles.
        predicted = self._pipe.predict(
            tensor, prediction_length=horizon, limit_prediction_length=True
        )
        if self._device == "mps":
            torch.mps.synchronize()
        values = predicted.detach().to("cpu").numpy()
        return quantile_batch(values, self._trained, requested, horizon)

    def _load_pipeline(self, init: Init) -> tuple[Any, str, tuple[float, ...]]:
        torch: Any = importlib.import_module("torch")
        chronos: Any = importlib.import_module("chronos")
        weights = Path(init.weights_dir) / MODEL_REVISION
        if not (weights / "model.safetensors").is_file():
            raise AdapterError("bad_input", "The model weights are not installed.")
        if init.threads > 0:
            torch.set_num_threads(init.threads)
        mps_ready = init.backend == "mps" and bool(torch.backends.mps.is_available())
        device = "mps" if mps_ready else "cpu"
        pipe: Any = chronos.ChronosBoltPipeline.from_pretrained(
            str(weights), torch_dtype=torch.float32, local_files_only=True
        )
        pipe.model.to(device)
        trained = tuple(float(level) for level in pipe.quantiles)
        return pipe, device, trained
