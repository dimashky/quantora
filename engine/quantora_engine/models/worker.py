"""One child process for one model. The engine never imports torch."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import threading
from pathlib import Path

import numpy as np
from pydantic import BaseModel
from quantora_protocol.arrays import read_array
from quantora_protocol.messages import (
    Bye,
    Cancel,
    Cancelled,
    Done,
    ErrorMsg,
    ForecastCmd,
    Init,
    ProtocolError,
    Ready,
    Unload,
    dump_line,
    parse_line,
)

from quantora_engine.models.sizing import HANDSHAKE_TIMEOUT_S

_STDERR_CAP = 2048
_LINE_CAP = 1024 * 1024


class WorkerFailure(Exception):
    """The worker broke the protocol or reported an error."""

    def __init__(self, message: str, *, code: str = "models.worker_protocol") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def build_worker_env(data_root: Path, threads: int) -> dict[str, str]:
    """An allowlist built from scratch. Nothing from the parent environment is copied."""
    home = data_root / "tmp" / "models" / "home"
    tmp = data_root / "tmp" / "models"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    count = str(threads)
    return {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "C.UTF-8",
        "TMPDIR": str(tmp),
        "HOME": str(home),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1",
        "PYTORCH_ENABLE_MPS_FALLBACK": "0",
        "OMP_NUM_THREADS": count,
        "MKL_NUM_THREADS": count,
        "OPENBLAS_NUM_THREADS": count,
        "VECLIB_MAXIMUM_THREADS": count,
        "NUMEXPR_NUM_THREADS": count,
    }


def load_worker_array(out_dir: Path, file: str) -> np.ndarray:
    """Load a batch file and refuse anything that resolves outside `out_dir`."""
    return read_array(Path(file) if Path(file).is_absolute() else out_dir / file, out_dir)


class WorkerProcess:
    def __init__(
        self,
        interpreter: Path,
        model_id: str,
        data_root: Path,
        threads: int,
        *,
        args: list[str] | None = None,
    ) -> None:
        self.interpreter = interpreter
        self.model_id = model_id
        self.data_root = data_root
        self.threads = threads
        self.args = ["-m", "quantora_protocol.fake"] if args is None else args
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = threading.Lock()
        self._stderr_task: asyncio.Task[None] | None = None
        self._log = logging.getLogger(f"quantora_engine.models.worker.{model_id}")

    @property
    def pid(self) -> int | None:
        proc = self._proc
        return None if proc is None else proc.pid

    async def spawn(self) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            str(self.interpreter),
            *self.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=build_worker_env(self.data_root, self.threads),
            start_new_session=False,
            limit=_LINE_CAP + 4096,
        )
        self._stderr_task = asyncio.create_task(self._drain_stderr())

    async def send(self, message: BaseModel) -> None:
        proc = self._require()
        assert proc.stdin is not None
        proc.stdin.write((dump_line(message) + "\n").encode())
        await proc.stdin.drain()

    async def read_message(self) -> object:
        proc = self._require()
        assert proc.stdout is not None
        try:
            line = await proc.stdout.readline()
        except (asyncio.LimitOverrunError, ValueError) as exc:
            self.kill()
            raise WorkerFailure("The worker sent a line longer than 1 MiB.") from exc
        if not line:
            raise WorkerFailure("The worker closed its output.")
        if len(line) > _LINE_CAP:
            self.kill()
            raise WorkerFailure("The worker sent a line longer than 1 MiB.")
        try:
            return parse_line(line.decode().rstrip("\n"))
        except ProtocolError as exc:
            self.kill()
            raise WorkerFailure("The worker sent a line that is not protocol JSON.") from exc

    async def handshake(self, init: Init, *, timeout_s: float = HANDSHAKE_TIMEOUT_S) -> Ready:
        if self._proc is None:
            await self.spawn()
        await self.send(init)
        message = await asyncio.wait_for(self.read_message(), timeout_s)
        if isinstance(message, ErrorMsg):
            raise WorkerFailure(message.message, code=message.code)
        if not isinstance(message, Ready):
            self.kill()
            raise WorkerFailure("The worker did not send ready.")
        return message

    async def exchange(self, message: ForecastCmd | Cancel | Unload) -> list[object]:
        await self.send(message)
        found: list[object] = []
        while True:
            item = await self.read_message()
            found.append(item)
            if isinstance(item, (Done, Cancelled, ErrorMsg, Bye)):
                return found

    def close_stdin(self) -> None:
        proc = self._proc
        if proc is not None and proc.stdin is not None:
            proc.stdin.close()

    def kill(self) -> None:
        """SIGKILL under a lock. Safe to call from a thread that must not await."""
        with self._lock:
            proc = self._proc
            if proc is None or proc.returncode is not None or not proc.pid:
                return
            try:
                os.kill(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                return

    async def reap(self, timeout: float = 0.2) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            await asyncio.wait_for(proc.wait(), timeout)
        except TimeoutError:
            self.kill()
            await proc.wait()
        if self._stderr_task is not None:
            try:
                await asyncio.wait_for(self._stderr_task, timeout)
            except TimeoutError:
                self._stderr_task.cancel()

    def _require(self) -> asyncio.subprocess.Process:
        if self._proc is None:
            raise WorkerFailure("The worker has not been started.")
        return self._proc

    async def _drain_stderr(self) -> None:
        """Read stderr in small chunks so a huge line cannot fill the pipe."""
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        stream = proc.stderr
        pending = bytearray()
        while True:
            block = await stream.read(4096)
            if not block:
                self._log_stderr(pending)
                return
            while True:
                newline = block.find(b"\n")
                if newline < 0:
                    self._append_stderr(pending, block)
                    break
                self._append_stderr(pending, block[:newline])
                self._log_stderr(pending)
                pending.clear()
                block = block[newline + 1 :]

    def _append_stderr(self, pending: bytearray, data: bytes) -> None:
        room = _STDERR_CAP - len(pending)
        if room > 0 and data:
            pending.extend(data[:room])

    def _log_stderr(self, pending: bytearray) -> None:
        if pending:
            self._log.info("%s", pending.decode(errors="replace"))
