"""Official Kronos worker. Torch is imported only while loading or seeding."""

from __future__ import annotations

import ctypes
import ctypes.util
import gc
import importlib
import os
import platform
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NoReturn

import numpy as np
from pydantic import BaseModel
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

from quantora_kronos.errors import AdapterError
from quantora_kronos.mapping import (
    build_frame,
    check_inputs,
    classify_error,
    plan_batches,
    seed_for,
    wallclock,
)
from quantora_kronos.pins import (
    ADAPTER_VERSION,
    CODE_COMMIT,
    MAX_CONTEXT,
    MODEL_REVISION,
    OUTPUT_CHANNELS,
    TOKENIZER_REVISION,
)

# Ruling: min_context stays 1. Equity timestamps use the tz the engine sends.
_MIN_CONTEXT = 1
_RUSAGE_INFO_V2 = 2

_SHORT = {
    "mps_unsupported_op": "This operation is not supported on MPS.",
    "mps_oom": "The GPU ran out of memory.",
    "oom": "The process ran out of memory.",
    "bad_input": "The forecast input was rejected.",
    "bad_output": "The forecast returned a non-finite value.",
    "network_attempt": "A network connection was refused.",
    "internal": "The forecast failed.",
}

Loader = Callable[[Init], tuple[Any, str, dict[str, str]]]
Seeder = Callable[[str, int], None]
Footprint = Callable[[], int]


class _RusageInfoV2(ctypes.Structure):
    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
        ("ri_child_user_time", ctypes.c_uint64),
        ("ri_child_system_time", ctypes.c_uint64),
        ("ri_child_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_child_interrupt_wkups", ctypes.c_uint64),
        ("ri_child_pageins", ctypes.c_uint64),
        ("ri_child_elapsed_abstime", ctypes.c_uint64),
        ("ri_diskio_bytesread", ctypes.c_uint64),
        ("ri_diskio_byteswritten", ctypes.c_uint64),
    ]


_lib: Any = None


def _libproc() -> Any:
    global _lib
    if _lib is None:
        path = ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib"
        lib = ctypes.CDLL(path, use_errno=True)
        lib.proc_pid_rusage.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(_RusageInfoV2),
        ]
        lib.proc_pid_rusage.restype = ctypes.c_int
        _lib = lib
    return _lib


def _phys_footprint() -> int:
    """Bytes of this process's physical footprint, or 0 when it cannot be read."""
    try:
        info = _RusageInfoV2()
        if _libproc().proc_pid_rusage(os.getpid(), _RUSAGE_INFO_V2, ctypes.byref(info)) != 0:
            return 0
        return int(info.ri_phys_footprint)
    except Exception:
        return 0


def _seed_torch(backend: str, seed: int) -> None:
    torch: Any = importlib.import_module("torch")
    torch.manual_seed(int(seed))
    if backend == "mps":
        torch.mps.manual_seed(int(seed))


@contextmanager
def _silence_stdout() -> Iterator[None]:
    """Keep library prints off the protocol stream. `from_pretrained` prints one line."""
    saved = sys.stdout
    with open(os.devnull, "w", encoding="utf-8") as sink:
        sys.stdout = sink
        try:
            yield
        finally:
            sys.stdout = saved


def _emit(message: BaseModel) -> None:
    sys.stdout.write(dump_line(message) + "\n")
    sys.stdout.flush()


def _fail(code: str, run_id: str | None) -> AdapterError:
    return AdapterError(code, _SHORT[code], retryable=False, run_id=run_id)


def _stack(frames: list[Any], horizon: int, run_id: str) -> np.ndarray:
    columns = list(OUTPUT_CHANNELS)
    rows: list[np.ndarray] = []
    for frame in frames:
        try:
            values = np.asarray(frame.loc[:, columns].to_numpy(), dtype=np.float64)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise AdapterError(
                "bad_output", "The forecast returned an unexpected table.", run_id=run_id
            ) from exc
        rows.append(values)
    try:
        stacked = np.ascontiguousarray(np.stack(rows, axis=0), dtype=np.float64)
    except ValueError as exc:
        raise AdapterError(
            "bad_output", "The forecast returned an unexpected table.", run_id=run_id
        ) from exc
    if stacked.shape != (len(frames), horizon, len(columns)):
        raise AdapterError(
            "bad_output", "The forecast returned an unexpected shape.", run_id=run_id
        )
    if not np.isfinite(stacked).all():
        raise _fail("bad_output", run_id)
    return stacked


class KronosAdapter:
    def __init__(
        self,
        loader: Loader | None = None,
        seeder: Seeder | None = None,
        footprint: Footprint | None = None,
    ) -> None:
        self._loader = loader if loader is not None else self._load_official
        self._seeder = seeder if seeder is not None else _seed_torch
        self._footprint = footprint if footprint is not None else _phys_footprint
        self._predictor: Any = None
        self._device = "cpu"
        self._held: list[Any] = []
        self._release_hook: Callable[[], None] | None = None

    def load(self, init: Init) -> Ready:
        if init.protocol != PROTOCOL_VERSION:
            raise AdapterError("bad_input", "The protocol version is not supported.")
        started = time.perf_counter()
        try:
            predictor, device, versions = self._loader(init)
        except AdapterError:
            raise
        except Exception as exc:
            code, retryable = classify_error(exc, init.backend)
            raise AdapterError(code, _SHORT[code], retryable=retryable) from exc
        self._predictor = predictor
        self._device = device if device in {"cpu", "mps"} else "cpu"
        fallback = None
        if init.backend == "mps" and self._device == "cpu":
            fallback = Fallback.model_validate(
                {"from": "mps", "to": "cpu", "reason_code": "mps_unavailable"}
            )
        backend: Any = self._device
        return Ready(
            protocol=PROTOCOL_VERSION,
            model_id=init.model_id,
            backend=backend,
            device=self._device,
            fallback=fallback,
            versions=Versions.model_validate(versions),
            load_ms=int((time.perf_counter() - started) * 1000),
            footprint_bytes=int(self._footprint()),
            outputs="sample_paths",
        )

    def run(self, cmd: ForecastCmd, cancel: threading.Event) -> None:
        started = time.perf_counter()
        context, timestamps, future, turnover = self._read(cmd)
        if cmd.params.sample_batch < 1 or cmd.params.horizon < 1:
            raise AdapterError(
                "bad_input", "The forecast settings are not usable.", run_id=cmd.run_id
            )
        check_inputs(
            context,
            timestamps,
            future,
            turnover,
            cmd.params.horizon,
            min_context=_MIN_CONTEXT,
        )
        try:
            frame = build_frame(context, turnover)
            x_ts = wallclock(timestamps, cmd.params.tz)
            y_ts = wallclock(future, cmd.params.tz)
            temperature, top_k, top_p = _sampling(cmd, cmd.run_id)
        except AdapterError:
            raise
        except Exception as exc:
            self._raise_draw(exc, cmd.run_id)
        if self._predictor is None:
            raise AdapterError("internal", "The model is not loaded.", run_id=cmd.run_id)
        horizon = cmd.params.horizon
        for index, (first, count) in enumerate(
            plan_batches(cmd.params.samples, cmd.params.sample_batch)
        ):
            if cancel.is_set():
                _emit(Cancelled(run_id=cmd.run_id, completed_samples=first))
                return
            batch_started = time.perf_counter()
            array = self._draw(
                frame, x_ts, y_ts, horizon, count, first, cmd, temperature, top_k, top_p
            )
            name = f"batch-{index}.arrow"
            write_array(Path(cmd.out_dir) / name, array)
            _emit(
                Batch(
                    run_id=cmd.run_id,
                    index=index,
                    first_sample=first,
                    count=count,
                    file=name,
                    ms=int((time.perf_counter() - batch_started) * 1000),
                )
            )
        _emit(
            Done(
                run_id=cmd.run_id,
                ms_total=int((time.perf_counter() - started) * 1000),
                samples=cmd.params.samples,
            )
        )

    def release(self) -> None:
        self._predictor = None
        self._held.clear()
        gc.collect()
        hook = self._release_hook
        self._release_hook = None
        if hook is not None:
            hook()

    def _read(
        self, cmd: ForecastCmd
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
        out = Path(cmd.out_dir)
        files = cmd.files
        try:
            context = read_array(out / files["context"], out)
            timestamps = read_array(out / files["timestamps"], out)
            future = read_array(out / files["future"], out)
            turnover = read_array(out / files["turnover"], out) if "turnover" in files else None
        except Exception as exc:
            raise AdapterError(
                "bad_input", "The forecast files could not be read.", run_id=cmd.run_id
            ) from exc
        return context, timestamps, future, turnover

    def _draw(
        self,
        frame: Any,
        x_ts: Any,
        y_ts: Any,
        horizon: int,
        count: int,
        first: int,
        cmd: ForecastCmd,
        temperature: float,
        top_k: int,
        top_p: float,
    ) -> np.ndarray:
        try:
            # Ruling: predict_batch is one draw when the batch has more than one row.
            # A single row stays on predict so its seed is seed_for(seed, first + i).
            if count > 1:
                self._seeder(self._device, seed_for(cmd.params.seed, first))
                drawn = self._predictor.predict_batch(
                    [frame] * count,
                    [x_ts] * count,
                    [y_ts] * count,
                    horizon,
                    T=temperature,
                    top_k=top_k,
                    top_p=top_p,
                    sample_count=1,
                    verbose=False,
                )
                if not isinstance(drawn, (list, tuple)) or len(drawn) != count:
                    raise AdapterError(
                        "bad_output",
                        "The forecast returned an unexpected table.",
                        run_id=cmd.run_id,
                    )
                frames = list(drawn)
            else:
                frames = []
                for offset in range(count):
                    self._seeder(self._device, seed_for(cmd.params.seed, first + offset))
                    frames.append(
                        self._predictor.predict(
                            frame,
                            x_ts,
                            y_ts,
                            horizon,
                            T=temperature,
                            top_k=top_k,
                            top_p=top_p,
                            sample_count=1,
                            verbose=False,
                        )
                    )
            return _stack(frames, horizon, cmd.run_id)
        except AdapterError:
            raise
        except Exception as exc:
            self._raise_draw(exc, cmd.run_id)

    def _raise_draw(self, exc: Exception, run_id: str) -> NoReturn:
        code, retryable = classify_error(exc, self._device)
        raise AdapterError(code, _SHORT[code], retryable=retryable, run_id=run_id) from exc

    def _load_official(self, init: Init) -> tuple[Any, str, dict[str, str]]:
        torch: Any = importlib.import_module("torch")
        # Importing the vendored package must not write __pycache__ into the pinned tree.
        sys.dont_write_bytecode = True
        vendor = str(Path(__file__).resolve().parents[1] / "vendor")
        if vendor not in sys.path:
            sys.path.insert(0, vendor)
        model_mod: Any = importlib.import_module("model")
        weights = Path(init.weights_dir)
        model_dir = weights / MODEL_REVISION
        tokenizer_dir = weights / TOKENIZER_REVISION
        if not (model_dir / "model.safetensors").is_file():
            raise AdapterError("bad_input", "The model weights are not installed.")
        if not (tokenizer_dir / "model.safetensors").is_file():
            raise AdapterError("bad_input", "The tokenizer weights are not installed.")
        mps_ready = init.backend == "mps" and bool(torch.backends.mps.is_available())
        device = "mps" if mps_ready else "cpu"
        try:
            with _silence_stdout():
                tokenizer: Any = model_mod.KronosTokenizer.from_pretrained(str(tokenizer_dir))
                model: Any = model_mod.Kronos.from_pretrained(str(model_dir))
                tokenizer.eval()
                model.eval()
                predictor: Any = model_mod.KronosPredictor(
                    model, tokenizer, device=device, max_context=MAX_CONTEXT
                )
        except AdapterError:
            raise
        except Exception as exc:
            code, retryable = classify_error(exc, device)
            raise AdapterError(code, _SHORT[code], retryable=retryable) from exc
        self._held = [predictor, model, tokenizer]

        def release_hook() -> None:
            if device == "mps":
                torch.mps.empty_cache()

        self._release_hook = release_hook
        versions = {
            "python": platform.python_version(),
            "torch": str(torch.__version__),
            "adapter": f"quantora_kronos {ADAPTER_VERSION} kronos {CODE_COMMIT[:12]}",
        }
        return predictor, device, versions


def _sampling(cmd: ForecastCmd, run_id: str) -> tuple[float, int, float]:
    raw = cmd.params.sampling
    try:
        temperature = float(raw["temperature"])
        top_k = int(raw["top_k"])
        top_p = float(raw["top_p"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AdapterError(
            "bad_input", "The sampling settings are incomplete.", run_id=run_id
        ) from exc
    return temperature, top_k, top_p
