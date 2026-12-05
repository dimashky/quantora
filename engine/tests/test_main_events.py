"""`/events` over a real uvicorn server (the spawned engine), not Starlette's TestClient.

The TestClient speaks the ASGI WebSocket protocol directly, so it cannot notice that uvicorn
has no WebSocket implementation installed: then uvicorn answers every upgrade as plain HTTP,
the token middleware sees a request without `Authorization`, and the browser gets a 401.
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Origin, Subprotocol

pytestmark = pytest.mark.slow

TOKEN = "events-token-" + "e" * 48
INIT = {"type": "init", "token": TOKEN, "secrets": {}}
PROTOCOL = "quantora.v1"
ORIGIN = "http://localhost:1420"  # the dev UI's origin; Tauri's is allowed too


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[tuple[subprocess.Popen[str], int]]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "quantora_engine"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)},
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(INIT) + "\n")
        proc.stdin.flush()
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: lines.put(proc.stdout.readline()), daemon=True).start()  # type: ignore[union-attr]
        match = re.fullmatch(r"READY port=(\d+)\n", lines.get(timeout=20))
        assert match
        yield proc, int(match.group(1))
    finally:
        if proc.poll() is None and proc.stdin is not None:
            proc.stdin.close()  # EOF => clean shutdown
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
        proc.wait(5)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def _open(port: int, token: str, host: str = "127.0.0.1", origin: str = ORIGIN) -> ClientConnection:
    return connect(
        f"ws://{host}:{port}/events",
        subprotocols=[Subprotocol(PROTOCOL), Subprotocol(f"token.{token}")],
        origin=Origin(origin),
        proxy=None,
        legacy=True,  # plain connection (no auto-reconnect iterator)
        open_timeout=5,
        close_timeout=2,
    )


def test_events_stream_over_real_server(
    engine: tuple[subprocess.Popen[str], int], tmp_path: Path
) -> None:
    proc, port = engine
    with _open(port, TOKEN) as ws:
        assert ws.subprotocol == PROTOCOL
        event = json.loads(ws.recv(timeout=10))  # the system monitor samples every second
        assert event["type"] == "system.metrics"
        assert "resources" in event["data"]

    assert proc.stdin is not None
    proc.stdin.close()
    assert proc.wait(5) == 0
    logs = "".join(p.read_text() for p in (tmp_path / "logs").glob("*.log*"))
    assert "No supported WebSocket library detected" not in logs
    assert TOKEN not in logs


def test_wrong_token_closes_with_4401(engine: tuple[subprocess.Popen[str], int]) -> None:
    _, port = engine
    with _open(port, "not-the-token") as ws:  # accepted, then closed: not an HTTP 401
        with pytest.raises(ConnectionClosed) as closed:
            ws.recv(timeout=5)
    assert closed.value.rcvd is not None
    assert closed.value.rcvd.code == 4401


def test_wrong_host_is_refused(engine: tuple[subprocess.Popen[str], int]) -> None:
    _, port = engine
    with pytest.raises(InvalidStatus) as refused:
        _open(port, TOKEN, host="localhost")
    assert refused.value.response.status_code == 403


def test_foreign_origin_closes_with_4403(engine: tuple[subprocess.Popen[str], int]) -> None:
    _, port = engine
    # The right token from a page on another origin: accepted, then closed with 4403.
    with _open(port, TOKEN, origin="http://evil.example") as ws:
        with pytest.raises(ConnectionClosed) as closed:
            ws.recv(timeout=5)
    assert closed.value.rcvd is not None
    assert closed.value.rcvd.code == 4403
