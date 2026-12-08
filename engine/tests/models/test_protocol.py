"""Wire protocol: strict JSON lines and Arrow IPC arrays."""

import json
from pathlib import Path

import numpy as np
import pytest
from quantora_protocol.arrays import read_array, write_array
from quantora_protocol.messages import (
    Batch,
    Bye,
    Cancel,
    Cancelled,
    Done,
    ErrorMsg,
    ForecastCmd,
    ForecastParams,
    Init,
    ProtocolError,
    Ready,
    Unload,
    Versions,
    dump_line,
    parse_line,
)


def _init() -> Init:
    return Init(
        protocol=1,
        model_id="fake",
        backend="cpu",
        weights_dir="/w",
        run_root="/r",
        threads=2,
        log_level="info",
    )


def _forecast() -> ForecastCmd:
    return ForecastCmd(
        run_id="run-1",
        out_dir="/tmp/run-1",
        files={"context": "context.arrow"},
        params=ForecastParams(
            horizon=3,
            samples=2,
            sample_batch=2,
            seed=7,
            sampling={"temperature": 1.0, "top_p": 0.9, "top_k": 0},
            channels=["close"],
            quantiles=None,
        ),
    )


def test_forecast_params_defaults_tz_to_utc_and_rejects_unknown_fields() -> None:
    params = _forecast().params
    assert params.tz == "UTC"
    explicit = ForecastParams(
        horizon=3,
        samples=2,
        sample_batch=2,
        seed=7,
        sampling={"temperature": 1.0, "top_p": 0.9, "top_k": 0},
        channels=["close"],
        tz="America/New_York",
    )
    assert explicit.tz == "America/New_York"
    raw = json.loads(dump_line(_forecast()))
    raw["params"]["extra"] = 1
    with pytest.raises(ProtocolError):
        parse_line(json.dumps(raw))


def test_parse_rejects_unknown_field_and_unknown_type() -> None:
    bad_field = dump_line(_init())[:-1] + ',"extra":1}'
    with pytest.raises(ProtocolError):
        parse_line(bad_field)
    with pytest.raises(ProtocolError):
        parse_line('{"type":"nope"}')


def test_parse_rejects_non_json_and_line_over_1mib() -> None:
    with pytest.raises(ProtocolError):
        parse_line("not json")
    with pytest.raises(ProtocolError, match="1 MiB"):
        parse_line("{" + ("x" * (1024 * 1024)) + "}")
    # 1 MiB is bytes. These characters are under the character cap and over the byte cap.
    wide = "\u00ff" * 600_000
    assert len(wide) < 1024 * 1024
    assert len(wide.encode()) > 1024 * 1024
    with pytest.raises(ProtocolError, match="1 MiB"):
        parse_line(wide)


def test_round_trip_each_message_type() -> None:
    ready = Ready(
        protocol=1,
        model_id="fake",
        backend="cpu",
        device="cpu",
        fallback=None,
        versions=Versions(python="3.12.4", torch="none", adapter="fake"),
        load_ms=1,
        footprint_bytes=10,
        outputs="sample_paths",
    )
    messages = [
        _init(),
        _forecast(),
        Cancel(run_id="run-1"),
        Unload(),
        ready,
        Batch(run_id="run-1", index=0, first_sample=0, count=2, file="b.arrow", ms=3),
        Done(run_id="run-1", ms_total=4, samples=2),
        Cancelled(run_id="run-1", completed_samples=0),
        ErrorMsg(run_id="run-1", code="bad_input", message="no", retryable_on_cpu=False),
        Bye(),
    ]
    for message in messages:
        again = parse_line(dump_line(message))
        assert again.model_dump() == message.model_dump()


def test_arrow_round_trip_preserves_shape_and_dtype(tmp_path: Path) -> None:
    values = np.arange(12, dtype=np.float64).reshape(3, 2, 2)
    path = tmp_path / "values.arrow"
    write_array(path, values)
    got = read_array(path, tmp_path)
    assert got.shape == (3, 2, 2)
    assert got.dtype == np.float64
    assert np.array_equal(got, values)
    ints = np.array([1, 2, 3], dtype=np.int64)
    write_array(path, ints)
    assert np.array_equal(read_array(path, tmp_path), ints)


def test_read_array_refuses_path_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "run"
    root.mkdir()
    outside = tmp_path / "outside.arrow"
    write_array(outside, np.array([1.0], dtype=np.float64))
    with pytest.raises(ValueError, match="escapes"):
        read_array(outside, root)
    link = root / "link.arrow"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="escapes"):
        read_array(link, root)


def test_arrays_module_never_mentions_pickle_or_numpy_load() -> None:
    import quantora_protocol.arrays as arrays

    text = Path(arrays.__file__).read_text(encoding="utf-8")
    assert "pickle" not in text
    assert "numpy.load" not in text
    assert "np.load" not in text
    assert json.dumps({"ok": True})
