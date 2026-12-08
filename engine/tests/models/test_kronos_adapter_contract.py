"""KronosAdapter contract with a stub predictor. The default suite does not import torch."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from quantora_kronos import pins
from quantora_kronos.adapter import KronosAdapter
from quantora_kronos.mapping import seed_for
from quantora_protocol.arrays import read_array, write_array
from quantora_protocol.messages import (
    Batch,
    Cancelled,
    Done,
    ForecastCmd,
    ForecastParams,
    Init,
    Ready,
    dump_line,
    parse_line,
)
from quantora_protocol.runtime import AdapterError

from quantora_engine.models.catalog import CATALOG

COLUMNS = ["open", "high", "low", "close", "volume", "amount"]
VERSIONS = {"python": "3.12.0", "torch": "none", "adapter": "stub"}
_EPOCH = 1_710_000_000_000


class StubPredictor:
    def __init__(
        self,
        *,
        nan: bool = False,
        boom: bool = False,
        cancel: threading.Event | None = None,
    ) -> None:
        self.nan = nan
        self.boom = boom
        self.cancel = cancel
        self.calls: list[tuple[str, int]] = []
        self.columns: list[str] = []
        self.hours: list[int] = []
        self.kwargs: list[dict[str, Any]] = []
        self._last_seed = 0

    def note_seed(self, seed: int) -> None:
        self._last_seed = seed

    def _frame(self, horizon: int) -> pd.DataFrame:
        values = np.full((horizon, 6), float(self._last_seed), dtype=np.float64)
        if self.nan:
            values[0, 0] = np.nan
        return pd.DataFrame(values, columns=COLUMNS)

    def _touch(self, kind: str, frame: pd.DataFrame, x_ts: pd.Series, draw: dict[str, Any]) -> None:
        if self.boom:
            raise RuntimeError(
                "The operator 'aten::x' is not currently implemented for the MPS device"
            )
        self.calls.append((kind, self._last_seed))
        self.columns = list(frame.columns)
        self.hours.append(int(x_ts.iloc[0].hour))
        self.kwargs.append(draw)
        if self.cancel is not None and len(self.calls) == 1:
            self.cancel.set()

    def predict(
        self,
        frame: pd.DataFrame,
        x_ts: pd.Series,
        y_ts: pd.Series,
        horizon: int,
        **draw: Any,
    ) -> pd.DataFrame:
        self._touch("predict", frame, x_ts, draw)
        return self._frame(horizon)

    def predict_batch(
        self,
        frames: list[pd.DataFrame],
        x_list: list[pd.Series],
        y_list: list[pd.Series],
        horizon: int,
        **draw: Any,
    ) -> list[pd.DataFrame]:
        self._touch("predict_batch", frames[0], x_list[0], draw)
        return [self._frame(horizon) for _ in frames]


class Recorder:
    def __init__(self, predictor: StubPredictor) -> None:
        self.predictor = predictor
        self.seeds: list[tuple[str, int]] = []

    def __call__(self, backend: str, seed: int) -> None:
        self.seeds.append((backend, seed))
        self.predictor.note_seed(seed)


def _init(folder: Path, backend: str = "cpu") -> Init:
    return Init(
        protocol=1,
        model_id="kronos-base",
        backend=backend,  # type: ignore[arg-type]
        weights_dir=str(folder),
        run_root=str(folder),
        threads=1,
        log_level="info",
    )


def _cmd(
    folder: Path,
    *,
    rows: int = 64,
    horizon: int = 4,
    samples: int = 3,
    sample_batch: int = 1,
    seed: int = 7,
    tz: str = "UTC",
    columns: int = 5,
    turnover: bool = False,
) -> ForecastCmd:
    out = folder / "out"
    out.mkdir(parents=True, exist_ok=True)
    timestamps = _EPOCH + np.arange(rows, dtype=np.int64) * 60_000
    future = timestamps[-1] + np.arange(1, horizon + 1, dtype=np.int64) * 60_000
    write_array(out / "context.arrow", np.ones((rows, columns), dtype=np.float64))
    write_array(out / "timestamps.arrow", timestamps)
    write_array(out / "future.arrow", future)
    files = {
        "context": "context.arrow",
        "timestamps": "timestamps.arrow",
        "future": "future.arrow",
    }
    if turnover:
        write_array(out / "turnover.arrow", np.full(rows, 3.0, dtype=np.float64))
        files["turnover"] = "turnover.arrow"
    return ForecastCmd(
        run_id="run-1",
        out_dir=str(out),
        files=files,
        params=ForecastParams(
            horizon=horizon,
            samples=samples,
            sample_batch=sample_batch,
            seed=seed,
            sampling={"temperature": 0.8, "top_k": 4, "top_p": 0.7},
            channels=list(pins.OUTPUT_CHANNELS),
            tz=tz,
        ),
    )


def _adapter(
    predictor: StubPredictor,
    *,
    device: str = "cpu",
    backend_for_loader: str | None = None,
) -> tuple[KronosAdapter, Recorder]:
    recorder = Recorder(predictor)

    def loader(init: Init) -> tuple[StubPredictor, str, dict[str, str]]:
        chosen = device
        if backend_for_loader == "unavailable" and init.backend == "mps":
            chosen = "cpu"
        return predictor, chosen, dict(VERSIONS)

    return KronosAdapter(loader=loader, seeder=recorder, footprint=lambda: 1), recorder


def _lines(capsys: pytest.CaptureFixture[str]) -> list[Any]:
    text = capsys.readouterr().out
    return [parse_line(line) for line in text.splitlines() if line]


def test_unknown_protocol_is_bad_input(tmp_path: Path) -> None:
    adapter, _recorder = _adapter(StubPredictor())
    init = _init(tmp_path).model_copy(update={"protocol": 9})
    with pytest.raises(AdapterError) as caught:
        adapter.load(init)
    assert caught.value.code == "bad_input"


def test_load_ready_round_trips(tmp_path: Path) -> None:
    adapter, _recorder = _adapter(StubPredictor())
    ready = adapter.load(_init(tmp_path))
    again = parse_line(dump_line(ready))
    assert isinstance(again, Ready)
    assert again == ready
    assert again.outputs == "sample_paths"
    assert again.backend == "cpu"
    assert again.device == "cpu"
    assert again.fallback is None
    assert again.footprint_bytes == 1
    assert again.model_id == "kronos-base"


def test_run_emits_batches_and_done(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    predictor = StubPredictor()
    adapter, recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    cmd = _cmd(tmp_path, samples=12, sample_batch=5, horizon=4, tz="America/New_York")
    adapter.run(cmd, threading.Event())
    messages = _lines(capsys)
    assert [type(message) for message in messages] == [Batch, Batch, Batch, Done]
    assert isinstance(messages[-1], Done)
    assert messages[-1].samples == 12
    assert messages[-1].run_id == "run-1"
    out = Path(cmd.out_dir)
    expected = [(0, 5), (5, 5), (10, 2)]
    for message, (first, count) in zip(messages[:-1], expected, strict=True):
        assert isinstance(message, Batch)
        assert message.first_sample == first
        assert message.count == count
        assert message.file == f"batch-{message.index}.arrow"
        values = read_array(out / message.file, out)
        assert values.shape == (count, 4, 6)
        assert values.dtype == np.float64
        assert np.isfinite(values).all()
        assert values[0, 0, 0] == seed_for(7, first)
    assert recorder.seeds == [("cpu", seed_for(7, first)) for first, _count in expected]
    assert [kind for kind, _seed in predictor.calls] == [
        "predict_batch",
        "predict_batch",
        "predict_batch",
    ]
    assert predictor.kwargs[0] == {
        "T": 0.8,
        "top_k": 4,
        "top_p": 0.7,
        "sample_count": 1,
        "verbose": False,
    }
    assert predictor.hours[0] == 11
    assert predictor.columns == ["open", "high", "low", "close", "volume"]


def test_single_draw_seeds_do_not_depend_on_a_larger_batch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A count of 1 calls predict at seed_for(seed, first + i). A larger batch seeds once."""
    alone_predictor = StubPredictor()
    alone, alone_recorder = _adapter(alone_predictor)
    alone.load(_init(tmp_path / "one"))
    alone.run(_cmd(tmp_path / "one", samples=6, sample_batch=1), threading.Event())
    capsys.readouterr()
    mixed_predictor = StubPredictor()
    mixed, mixed_recorder = _adapter(mixed_predictor)
    mixed.load(_init(tmp_path / "five"))
    mixed.run(_cmd(tmp_path / "five", samples=6, sample_batch=5), threading.Event())
    singles = [seed for _backend, seed in alone_recorder.seeds]
    assert singles == [seed_for(7, i) for i in range(6)]
    assert [kind for kind, _seed in alone_predictor.calls] == ["predict"] * 6
    assert [seed for _backend, seed in mixed_recorder.seeds] == [seed_for(7, 0), seed_for(7, 5)]
    assert [kind for kind, _seed in mixed_predictor.calls] == ["predict_batch", "predict"]
    assert mixed_recorder.seeds[-1][1] == singles[5]


def test_cancel_before_the_second_batch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cancel = threading.Event()
    predictor = StubPredictor(cancel=cancel)
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    adapter.run(_cmd(tmp_path, samples=12, sample_batch=5), cancel)
    messages = _lines(capsys)
    assert len(messages) == 2
    assert isinstance(messages[0], Batch)
    assert messages[0].count == 5
    assert isinstance(messages[1], Cancelled)
    assert messages[1].completed_samples == 5
    assert messages[1].run_id == "run-1"


def test_non_finite_output_is_bad_output(tmp_path: Path) -> None:
    predictor = StubPredictor(nan=True)
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    with pytest.raises(AdapterError) as caught:
        adapter.run(_cmd(tmp_path, samples=1, sample_batch=1), threading.Event())
    assert caught.value.code == "bad_output"
    assert caught.value.run_id == "run-1"


def test_mps_unimplemented_op_is_retryable(tmp_path: Path) -> None:
    predictor = StubPredictor(boom=True)
    adapter, _recorder = _adapter(predictor, device="mps")
    ready = adapter.load(_init(tmp_path, backend="mps"))
    assert ready.backend == "mps"
    assert ready.fallback is None
    with pytest.raises(AdapterError) as caught:
        adapter.run(_cmd(tmp_path, samples=1, sample_batch=1), threading.Event())
    assert caught.value.code == "mps_unsupported_op"
    assert caught.value.retryable is True
    assert caught.value.run_id == "run-1"


def test_unavailable_mps_is_a_cpu_fallback(tmp_path: Path) -> None:
    adapter, _recorder = _adapter(StubPredictor(), backend_for_loader="unavailable")
    ready = adapter.load(_init(tmp_path, backend="mps"))
    assert ready.device == "cpu"
    assert ready.backend == "cpu"
    assert ready.fallback is not None
    assert ready.fallback.origin == "mps"
    assert ready.fallback.to == "cpu"
    assert ready.fallback.reason_code == "mps_unavailable"
    again = parse_line(dump_line(ready))
    assert isinstance(again, Ready)
    assert again.fallback is not None
    assert again.fallback.reason_code == "mps_unavailable"


def test_overlong_context_does_not_touch_the_predictor(tmp_path: Path) -> None:
    predictor = StubPredictor()
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    with pytest.raises(AdapterError) as caught:
        adapter.run(_cmd(tmp_path, rows=513, samples=2, sample_batch=2), threading.Event())
    assert caught.value.code == "bad_input"
    assert predictor.calls == []


def test_one_bar_context_is_drawn(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    predictor = StubPredictor()
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    adapter.run(_cmd(tmp_path, rows=1, samples=1, sample_batch=1, horizon=2), threading.Event())
    messages = _lines(capsys)
    assert isinstance(messages[-1], Done)
    assert predictor.calls


def test_turnover_is_passed_as_amount(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    predictor = StubPredictor()
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    adapter.run(_cmd(tmp_path, samples=1, sample_batch=1, turnover=True), threading.Event())
    capsys.readouterr()
    assert predictor.columns == ["open", "high", "low", "close", "volume", "amount"]


def test_ohlc_frame_omits_volume(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    predictor = StubPredictor()
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    adapter.run(_cmd(tmp_path, samples=1, sample_batch=1, columns=4), threading.Event())
    capsys.readouterr()
    assert predictor.columns == ["open", "high", "low", "close"]


def test_missing_file_is_bad_input_without_a_path(tmp_path: Path) -> None:
    predictor = StubPredictor()
    adapter, _recorder = _adapter(predictor)
    adapter.load(_init(tmp_path))
    cmd = _cmd(tmp_path, samples=1, sample_batch=1)
    (Path(cmd.out_dir) / "context.arrow").unlink()
    with pytest.raises(AdapterError) as caught:
        adapter.run(cmd, threading.Event())
    assert caught.value.code == "bad_input"
    assert str(tmp_path) not in caught.value.message
    assert predictor.calls == []


def test_adapter_module_does_not_import_torch() -> None:
    worker = Path(__file__).resolve().parents[2] / "workers" / "kronos"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(worker)
    code = "import quantora_kronos.adapter, sys; assert 'torch' not in sys.modules"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr


def test_pins_match_the_catalog() -> None:
    spec = CATALOG["kronos-base"]
    assert pins.CODE_COMMIT == spec.code_commit
    assert pins.CODE_REPO == spec.code_repo
    assert pins.OUTPUT_CHANNELS == spec.channels
    assert pins.MAX_CONTEXT == spec.max_context
    revisions = {weight.repo_id: weight.revision for weight in spec.weights}
    assert revisions[pins.MODEL_REPO] == pins.MODEL_REVISION
    assert revisions[pins.TOKENIZER_REPO] == pins.TOKENIZER_REVISION
