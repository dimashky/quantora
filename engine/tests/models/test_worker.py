"""Worker process: handshake, environment, kill, and the fake model's knobs."""

import asyncio
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from quantora_protocol.messages import Done, ErrorMsg, ForecastCmd, ForecastParams, Init, Unload

from quantora_engine.core.secrets import SecretStore
from quantora_engine.models.worker import (
    WorkerFailure,
    WorkerProcess,
    build_worker_env,
    load_worker_array,
)


def _init(weights: Path, *, backend: str = "cpu") -> Init:
    return Init(
        protocol=1,
        model_id="fake",
        backend=backend,  # type: ignore[arg-type]
        weights_dir=str(weights),
        run_root=str(weights.parent),
        threads=2,
        log_level="info",
    )


def _forecast(out: Path) -> ForecastCmd:
    out.mkdir(parents=True, exist_ok=True)
    return ForecastCmd(
        run_id="run-1",
        out_dir=str(out),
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


def _scenario(weights: Path, payload: dict[str, object]) -> None:
    weights.mkdir(parents=True, exist_ok=True)
    (weights / "scenario.json").write_text(json.dumps(payload), encoding="utf-8")


def _worker(tmp_path: Path) -> WorkerProcess:
    return WorkerProcess(Path(sys.executable), "probe", tmp_path, 2)


async def test_handshake_ready(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    weights.mkdir()
    worker = _worker(tmp_path)
    ready = await worker.handshake(_init(weights))
    assert ready.model_id == "fake"
    assert ready.protocol == 1
    assert ready.outputs == "sample_paths"
    await worker.exchange(Unload())
    await worker.reap()


async def test_env_allowlist_excludes_secret_token_and_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALPACA_SECRET", "secret-alpaca-value")
    monkeypatch.setenv("HF_TOKEN", "hf-token-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example")
    store = SecretStore()
    store.set("alpaca.secret_key", "alpaca-store-secret-value")
    env = build_worker_env(tmp_path, 2)
    # The script is constant: secret values stay off the command line.
    # The child writes its own environment into TMPDIR.
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['TMPDIR'], 'child.json').write_text(\n"
        "    json.dumps({'env': dict(os.environ), 'argv': sys.argv})\n"
        ")\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    blob = (Path(env["TMPDIR"]) / "child.json").read_text(encoding="utf-8")
    visible = blob + proc.stderr + " ".join(proc.args)
    for forbidden in (
        "secret-alpaca-value",
        "hf-token-value",
        "http://proxy.example",
        "alpaca-store-secret-value",
        "ALPACA_SECRET",
        "HF_TOKEN",
        "HTTPS_PROXY",
        "alpaca.secret_key",
    ):
        assert forbidden not in visible
    assert store.get("alpaca.secret_key") == "alpaca-store-secret-value"
    child_env = json.loads(blob)["env"]
    assert child_env["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin"
    assert child_env["LANG"] == "C.UTF-8"
    assert child_env["HOME"] == env["HOME"]
    assert child_env["TMPDIR"] == env["TMPDIR"]
    assert child_env["HF_HUB_OFFLINE"] == "1"
    assert child_env["TRANSFORMERS_OFFLINE"] == "1"
    assert child_env["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert child_env["DO_NOT_TRACK"] == "1"
    assert child_env["PYTORCH_ENABLE_MPS_FALLBACK"] == "0"
    for name in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        assert child_env[name] == "2"
    # macOS inserts this after exec; it is not part of the allowlist we pass in.
    extra = set(child_env) - set(env)
    assert extra <= {"__CF_USER_TEXT_ENCODING"}
    for key, value in env.items():
        assert child_env[key] == value


async def test_stderr_is_drained_and_capped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"stderr_line": "z" * 5000})
    caplog.set_level(logging.INFO, logger="quantora_engine.models.worker.probe")
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    await asyncio.sleep(0.05)
    logged = [rec.getMessage() for rec in caplog.records]
    assert logged
    assert all(len(line) <= 2048 for line in logged)
    await worker.reap()

    # A line past the stream limit must still be drained, capped, and not block exit.
    script = (
        "import sys\n"
        "sys.stderr.buffer.write(b'Q' * 1_200_000 + b'\\n')\n"
        "sys.stderr.buffer.write(b'stderr-ok\\n')\n"
        "sys.stderr.buffer.flush()\n"
    )
    big = WorkerProcess(Path(sys.executable), "big", tmp_path, 1, args=["-c", script])
    caplog.set_level(logging.INFO, logger="quantora_engine.models.worker.big")
    await big.spawn()
    await asyncio.wait_for(big.reap(timeout=5), 6)
    assert big._proc is not None
    assert big._proc.returncode == 0
    big_lines = [rec.getMessage() for rec in caplog.records if rec.name.endswith(".big")]
    assert "stderr-ok" in big_lines
    assert "Q" * 2048 in big_lines
    assert all(len(line) <= 2048 for line in big_lines)


async def test_stdout_garbage_kills_worker(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"garbage": True})
    worker = _worker(tmp_path)
    with pytest.raises(WorkerFailure) as caught:
        await worker.handshake(_init(weights))
    assert caught.value.code == "models.worker_protocol"
    await worker.reap()


async def test_eof_on_stdin_exits_child(tmp_path: Path) -> None:
    worker = _worker(tmp_path)
    await worker.spawn()
    worker.close_stdin()
    await asyncio.wait_for(worker.reap(timeout=2), 3)
    assert worker._proc is not None
    assert worker._proc.returncode == 0


async def test_kill_and_reap(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"hang": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    assert worker.pid is not None
    assert os.getpgid(worker.pid) == os.getpgrp()
    assert not asyncio.iscoroutinefunction(worker.kill)
    task = asyncio.create_task(worker.exchange(_forecast(tmp_path / "out")))
    await asyncio.sleep(0.05)
    worker.kill()
    await worker.reap()
    with pytest.raises(WorkerFailure):
        await task
    assert worker._proc is not None
    assert worker._proc.returncode is not None


_GUARD_PROBE = """\
import socket
import tempfile
from pathlib import Path

from quantora_protocol.guard import NetworkAttempt, install

install()


def classify(fn):
    try:
        fn()
    except NetworkAttempt:
        return "refused"
    except OSError:
        return "allowed"
    return "allowed"


def attempt(family, address):
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        return classify(lambda: sock.connect(address))
    finally:
        sock.close()


print("public", attempt(socket.AF_INET, ("8.8.8.8", 443)))
print("localhost", attempt(socket.AF_INET, ("localhost", 9)))
print("v4", attempt(socket.AF_INET, ("127.0.0.1", 1)))
print("v6", attempt(socket.AF_INET6, ("::1", 1)))
print("create", classify(lambda: socket.create_connection(("1.2.3.4", 9), timeout=0.5)))

folder = Path(tempfile.mkdtemp())
path = folder / "s.sock"
server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
server.bind(str(path))
server.listen(1)
client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
try:
    print("unix", classify(lambda: client.connect(str(path))))
finally:
    client.close()
    server.close()
"""


async def test_socket_guard_refuses_connect(tmp_path: Path) -> None:
    probe = tmp_path / "guard_probe.py"
    probe.write_text(_GUARD_PROBE, encoding="utf-8")
    checked = subprocess.run(
        [sys.executable, str(probe)],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert checked.returncode == 0, checked.stderr
    verdict = dict(line.split() for line in checked.stdout.splitlines())
    assert verdict == {
        "public": "refused",
        "localhost": "refused",
        "v4": "allowed",
        "v6": "allowed",
        "create": "refused",
        "unix": "allowed",
    }

    weights = tmp_path / "weights"
    _scenario(weights, {"network_attempt": True})
    worker = _worker(tmp_path)
    with pytest.raises(WorkerFailure) as caught:
        await worker.handshake(_init(weights))
    assert caught.value.code == "network_attempt"
    await worker.reap()


async def test_fake_samples_are_deterministic(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    weights.mkdir()
    out = tmp_path / "out"
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    first = await worker.exchange(_forecast(out))
    await worker.reap()
    worker2 = _worker(tmp_path)
    await worker2.handshake(_init(weights))
    second = await worker2.exchange(_forecast(out))
    await worker2.reap()
    assert isinstance(first[-1], Done) and isinstance(second[-1], Done)
    values = load_worker_array(out, "batch-0.arrow")
    assert values.shape == (2, 3, 1)
    assert values[0, 0, 0] == 7
    assert values[1, 2, 0] == 7 + 1 + 2
    again = load_worker_array(out, "batch-0.arrow")
    assert np.array_equal(values, again)


async def test_fake_crash_at_batch(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"crash_at_batch": 0})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    with pytest.raises(WorkerFailure):
        await worker.exchange(_forecast(tmp_path / "out"))
    await worker.reap()


async def test_fake_mps_unsupported(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"mps_unsupported": True})
    worker = _worker(tmp_path)
    with pytest.raises(WorkerFailure) as caught:
        await worker.handshake(_init(weights, backend="mps"))
    assert caught.value.code == "mps_unsupported_op"
    await worker.reap()


async def test_fake_hang_answers_cancel(tmp_path: Path) -> None:
    from quantora_protocol.messages import Cancel, Cancelled

    weights = tmp_path / "weights"
    _scenario(weights, {"hang": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    task = asyncio.create_task(worker.exchange(_forecast(tmp_path / "out")))
    await asyncio.sleep(0.05)
    await worker.send(Cancel(run_id="run-1"))
    messages = await asyncio.wait_for(task, 2)
    assert isinstance(messages[-1], Cancelled)
    await worker.reap()


async def test_fake_ignore_cancel(tmp_path: Path) -> None:
    from quantora_protocol.messages import Cancel

    weights = tmp_path / "weights"
    _scenario(weights, {"hang": True, "ignore_cancel": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    task = asyncio.create_task(worker.exchange(_forecast(tmp_path / "out")))
    await asyncio.sleep(0.05)
    await worker.send(Cancel(run_id="run-1"))
    await asyncio.sleep(0.1)
    assert not task.done()
    worker.kill()
    await worker.reap()
    with pytest.raises(WorkerFailure):
        await task


async def test_fake_non_finite_output(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"non_finite": True})
    out = tmp_path / "out"
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    await worker.exchange(_forecast(out))
    values = load_worker_array(out, "batch-0.arrow")
    assert not np.isfinite(values[0, 0, 0])
    await worker.reap()


async def test_fake_giant_line(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"giant_line": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    with pytest.raises(WorkerFailure) as caught:
        await worker.exchange(_forecast(tmp_path / "out"))
    assert caught.value.code == "models.worker_protocol"
    await worker.reap()


async def test_fake_outside_path(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"outside_path": True})
    out = tmp_path / "out"
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    messages = await worker.exchange(_forecast(out))
    batch = messages[0]
    assert not isinstance(batch, (Done, ErrorMsg))
    file_name = batch.file
    with pytest.raises(ValueError, match="escapes"):
        load_worker_array(out, file_name)
    await worker.reap()
