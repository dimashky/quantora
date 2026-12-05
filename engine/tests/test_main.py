"""The process boundary: spawn the engine, hand it an init line, wait for READY."""

import json
import os
import queue
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

TOKEN = "handshake-token-" + "f" * 48
SECRET = "SKhandshakeSECRET987654"
INIT: dict[str, object] = {"type": "init", "token": TOKEN, "secrets": {"alpaca.secret_key": SECRET}}


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[subprocess.Popen[str]]:
    env = {**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)}
    proc = subprocess.Popen(
        [sys.executable, "-m", "quantora_engine"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(5)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def _read_line(proc: subprocess.Popen[str], timeout: float) -> str:
    assert proc.stdout is not None
    out: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: out.put(proc.stdout.readline()), daemon=True).start()  # type: ignore[union-attr]
    return out.get(timeout=timeout)


def _send(proc: subprocess.Popen[str], msg: dict[str, object] | str) -> None:
    assert proc.stdin is not None
    proc.stdin.write((msg if isinstance(msg, str) else json.dumps(msg)) + "\n")
    proc.stdin.flush()


def _handshake(proc: subprocess.Popen[str]) -> int:
    _send(proc, INIT)
    line = _read_line(proc, timeout=20)
    match = re.fullmatch(r"READY port=(\d+)\n", line)
    assert match, f"unexpected stdout line: {line!r}"
    return int(match.group(1))


def test_main_handshake(engine: subprocess.Popen[str], tmp_path: Path) -> None:
    port = _handshake(engine)
    r = httpx.get(
        f"http://127.0.0.1:{port}/health",
        headers={"Authorization": f"Bearer {TOKEN}"},
        timeout=5,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    assert engine.stdin is not None
    engine.stdin.close()  # EOF => shutdown
    assert engine.wait(5) == 0
    assert engine.stdout is not None
    assert engine.stdout.read() == ""  # nothing after READY
    assert engine.stderr is not None
    assert engine.stderr.read() == ""  # logs go to file

    logs = "".join(p.read_text() for p in (tmp_path / "logs").glob("*.log*"))
    assert logs  # the engine logged to file
    assert TOKEN not in logs
    assert SECRET not in logs
    assert (tmp_path / "app.sqlite").exists()
    assert (tmp_path / "market.duckdb").exists()


def test_shutdown_message(engine: subprocess.Popen[str]) -> None:
    _handshake(engine)
    _send(engine, {"type": "shutdown"})
    assert engine.wait(5) == 0


@pytest.mark.parametrize("line", ["not json", json.dumps({"type": "shutdown"}), ""])
def test_bad_init_exits_nonzero(engine: subprocess.Popen[str], line: str) -> None:
    assert engine.stdin is not None
    if line:
        _send(engine, line)
    engine.stdin.close()
    assert engine.wait(10) != 0
    assert engine.stdout is not None and engine.stderr is not None
    assert engine.stdout.read() == ""
    assert "init" in engine.stderr.read()


_FAILING_STARTUP = """
from quantora_engine.context import EngineContext

async def boom(self):
    raise RuntimeError("startup exploded")

EngineContext.start = boom
from quantora_engine.__main__ import main
main()
"""


def test_failed_startup_exits_nonzero(tmp_path: Path) -> None:
    env = {**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)}
    proc = subprocess.run(
        [sys.executable, "-c", _FAILING_STARTUP],
        input=json.dumps(INIT) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""  # never READY
    assert json.loads(proc.stderr)["code"] == "engine.startup_failed"
    logs = "".join(p.read_text() for p in (tmp_path / "logs").glob("*.log*"))
    assert "startup exploded" in logs
    assert TOKEN not in logs


_STUBBORN_TASK = """
import asyncio
from quantora_engine.context import EngineContext
from quantora_engine.resources.manager import ResourceEstimate

_start = EngineContext.start

async def start(self):
    await _start(self)

    async def stubborn(tc, params):
        while True:  # never checkpoints
            await asyncio.sleep(0.01)

    self.queue.register("stubborn", stubborn)
    self.queue.submit("stubborn", {}, "background", ResourceEstimate(100, "io", "background"))

EngineContext.start = start
from quantora_engine.__main__ import main
main()
"""


def test_shutdown_within_budget_with_stubborn_task(tmp_path: Path) -> None:
    env = {**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)}
    proc = subprocess.Popen(
        [sys.executable, "-c", _STUBBORN_TASK],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        _handshake(proc)
        started = time.monotonic()
        _send(proc, {"type": "shutdown"})
        assert proc.wait(6) == 0
        assert time.monotonic() - started <= 4.0
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(5)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()
    db = sqlite3.connect(tmp_path / "app.sqlite")
    try:
        states = [r[0] for r in db.execute("SELECT state FROM tasks")]
    finally:
        db.close()
    assert states == ["interrupted"]


_THREAD_BOUND_TASKS = """
import asyncio, time
from quantora_engine.context import EngineContext
from quantora_engine.resources.manager import ResourceEstimate

_start = EngineContext.start

async def start(self):
    await _start(self)

    def slow_query():
        with self.market_db.cursor() as cur:
            cur.execute("SELECT count(*) FROM range(100000000000) a")  # minutes

    async def duck(tc, params):
        await asyncio.to_thread(slow_query)

    async def sleeper(tc, params):
        await asyncio.to_thread(time.sleep, 60)  # a thread nothing can interrupt

    self.queue.register("duck", duck)
    self.queue.register("sleeper", sleeper)
    est = ResourceEstimate(100, "io", "interactive")
    self.queue.submit("duck", {}, "interactive", est)
    self.queue.submit("sleeper", {}, "interactive", est)

EngineContext.start = start
from quantora_engine.__main__ import main
main()
"""


def _spawn(script: str, tmp_path: Path) -> subprocess.Popen[str]:
    env = {**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)}
    return subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def _reap(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait(5)
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


def test_shutdown_within_budget_with_thread_bound_work(tmp_path: Path) -> None:
    proc = _spawn(_THREAD_BOUND_TASKS, tmp_path)
    try:
        _handshake(proc)
        time.sleep(0.5)  # both tasks are inside their worker threads
        started = time.monotonic()
        _send(proc, {"type": "shutdown"})
        assert proc.wait(8) == 0
        assert time.monotonic() - started <= 4.0
        assert proc.stdout is not None and proc.stdout.read() == ""
    finally:
        _reap(proc)
    db = sqlite3.connect(tmp_path / "app.sqlite")
    try:
        states = sorted(r[0] for r in db.execute("SELECT state FROM tasks"))
    finally:
        db.close()
    assert states == ["interrupted", "interrupted"]
    logs = "".join(p.read_text() for p in (tmp_path / "logs").glob("*.log*"))
    assert "Engine stopped." in logs


def test_locked_market_db_fails_startup_cleanly(tmp_path: Path) -> None:
    import duckdb

    holder = duckdb.connect(str(tmp_path / "market.duckdb"))  # this process holds the lock
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "quantora_engine"],
            input=json.dumps(INIT) + "\n",
            capture_output=True,
            text=True,
            env={**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)},
            timeout=30,
        )
    finally:
        holder.close()
    assert proc.returncode == 1
    assert proc.stdout == ""
    err = json.loads(proc.stderr)  # one JSON line, no traceback
    assert err["code"] == "store.locked" and err["hint"]
    logs = "".join(p.read_text() for p in (tmp_path / "logs").glob("*.log*"))
    assert "store.locked" in logs or "already open" in logs


_UNEXPECTED_STARTUP_ERROR = """
from quantora_engine.context import EngineContext

def boom(*args, **kwargs):
    raise RuntimeError("create exploded")

EngineContext.create = boom
from quantora_engine.__main__ import main
main()
"""


def test_unexpected_startup_error_is_reported(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", _UNEXPECTED_STARTUP_ERROR],
        input=json.dumps(INIT) + "\n",
        capture_output=True,
        text=True,
        env={**os.environ, "QUANTORA_DATA_DIR": str(tmp_path)},
        timeout=30,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    assert json.loads(proc.stderr)["code"] == "engine.startup_failed"
    logs = "".join(p.read_text() for p in (tmp_path / "logs").glob("*.log*"))
    assert "create exploded" in logs
    assert TOKEN not in logs


def test_secret_update_is_audited_without_its_value(
    engine: subprocess.Popen[str], tmp_path: Path
) -> None:
    _handshake(engine)
    new_value = "SKrotatedSECRET-24680"
    _send(engine, {"type": "secret.update", "name": "alpaca.key_id", "value": new_value})
    _send(engine, {"type": "secret.update", "name": "alpaca.key_id", "value": None})
    _send(engine, {"type": "shutdown"})
    assert engine.wait(5) == 0
    db = sqlite3.connect(tmp_path / "app.sqlite")
    try:
        rows = db.execute(
            "SELECT kind, action, target, detail FROM audit_log WHERE kind = 'secrets' ORDER BY id"
        ).fetchall()
        everything = str(db.execute("SELECT * FROM audit_log").fetchall())
    finally:
        db.close()
    assert rows == [
        ("secrets", "updated", "alpaca.key_id", None),
        ("secrets", "removed", "alpaca.key_id", None),
    ]
    assert new_value not in everything and SECRET not in everything


_BAD_MIGRATION = """
import sys
from pathlib import Path
from quantora_engine.store import sqlite as app_store

app_store.DEFAULT_MIGRATIONS = Path(sys.argv[1])
from quantora_engine.__main__ import main
main()
"""


def test_failed_migration_reports_the_backup_path(tmp_path: Path) -> None:
    import shutil

    from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

    data = tmp_path / "data"
    data.mkdir()
    AppDB.open(data / "app.sqlite", DEFAULT_MIGRATIONS).close()
    migrations = tmp_path / "migrations"
    shutil.copytree(DEFAULT_MIGRATIONS, migrations)
    version = len(list(migrations.glob("*.sql"))) + 1
    (migrations / f"{version:03d}_bad.sql").write_text("THIS IS NOT SQL;\n")

    proc = subprocess.run(
        [sys.executable, "-c", _BAD_MIGRATION, str(migrations)],
        input=json.dumps(INIT) + "\n",
        capture_output=True,
        text=True,
        env={**os.environ, "QUANTORA_DATA_DIR": str(data)},
        timeout=30,
    )
    assert proc.returncode == 1
    assert proc.stdout == ""
    err = json.loads(proc.stderr)  # the one line the shell reads
    backup = data / f"app.sqlite.pre-v{version}.bak"
    assert backup.exists()
    assert err["code"] == "store.migration_failed"
    assert err["hint"] == f"Your data was left unchanged. A backup was saved at {backup}."
