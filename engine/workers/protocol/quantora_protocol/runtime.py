"""Worker process loop. Stdin EOF exits immediately so a killed engine leaves no orphan."""

from __future__ import annotations

import os
import queue
import sys
import threading
from typing import Protocol

from pydantic import BaseModel

from quantora_protocol.guard import install as install_guard
from quantora_protocol.messages import (
    Bye,
    Cancel,
    ErrorMsg,
    ForecastCmd,
    Init,
    ProtocolError,
    Ready,
    Unload,
    dump_line,
    parse_line,
)


class AdapterError(Exception):
    def __init__(
        self, code: str, message: str, *, retryable: bool = False, run_id: str | None = None
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.run_id = run_id


class WorkerAdapter(Protocol):
    def load(self, init: Init) -> Ready: ...

    def run(self, cmd: ForecastCmd, cancel: threading.Event) -> None: ...

    def release(self) -> None: ...


def serve(adapter: WorkerAdapter) -> None:
    """Read stdin on a thread so cancel can land while a forecast is drawing samples."""
    install_guard()
    incoming: queue.Queue[tuple[str, object]] = queue.Queue()
    flags: dict[str, threading.Event] = {}
    flags_lock = threading.Lock()

    def flag_for(run_id: str) -> threading.Event:
        with flags_lock:
            event = flags.get(run_id)
            if event is None:
                event = threading.Event()
                flags[run_id] = event
            return event

    def emit(message: BaseModel) -> None:
        sys.stdout.write(dump_line(message) + "\n")
        sys.stdout.flush()

    def reader() -> None:
        while True:
            line = sys.stdin.readline()
            if line == "":
                os._exit(0)
            text = line[:-1] if line.endswith("\n") else line
            try:
                message = parse_line(text)
            except ProtocolError as exc:
                incoming.put(("bad", str(exc)))
                continue
            if isinstance(message, Cancel):
                flag_for(message.run_id).set()
                continue
            incoming.put(("msg", message))

    threading.Thread(target=reader, name="quantora-protocol-stdin", daemon=True).start()
    while True:
        kind, payload = incoming.get()
        if kind == "bad":
            emit(
                ErrorMsg(
                    run_id=None,
                    code="internal",
                    message=str(payload)[:500],
                    retryable_on_cpu=False,
                )
            )
            continue
        message = payload
        try:
            if isinstance(message, Init):
                emit(adapter.load(message))
            elif isinstance(message, ForecastCmd):
                adapter.run(message, flag_for(message.run_id))
            elif isinstance(message, Unload):
                adapter.release()
                emit(Bye())
                os._exit(0)
        except AdapterError as exc:
            known = {
                "mps_unsupported_op",
                "mps_oom",
                "oom",
                "bad_input",
                "bad_output",
                "network_attempt",
                "internal",
            }
            emit(
                ErrorMsg.model_validate(
                    {
                        "run_id": exc.run_id,
                        "code": exc.code if exc.code in known else "internal",
                        "message": exc.message[:500],
                        "retryable_on_cpu": exc.retryable,
                    }
                )
            )
