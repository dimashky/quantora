"""Worker entry that fails an MPS draw, or opens a socket the runtime guard must refuse.

`--force-network` calls `socket.create_connection(("8.8.8.8", 53))` before drawing.
Without that flag, `run` raises `mps_unsupported_op` when `init.backend` is `mps`.
"""

from __future__ import annotations

import socket
import sys
import threading

from quantora_kronos.adapter import KronosAdapter
from quantora_protocol.guard import NetworkAttempt
from quantora_protocol.messages import ForecastCmd, Init, Ready
from quantora_protocol.runtime import AdapterError, serve


def main() -> None:
    adapter = KronosAdapter()
    original_load = adapter.load
    original_run = adapter.run
    held = {"backend": "cpu"}
    force_network = "--force-network" in sys.argv[1:]

    def load(init: Init) -> Ready:
        held["backend"] = init.backend
        return original_load(init)

    def run(cmd: ForecastCmd, _cancel: threading.Event) -> None:
        if force_network:
            _force_network(cmd.run_id)
        if held["backend"] == "mps":
            raise AdapterError(
                "mps_unsupported_op",
                "This op is not supported on MPS.",
                retryable=True,
                run_id=cmd.run_id,
            )
        original_run(cmd, _cancel)

    adapter.load = load  # type: ignore[method-assign]
    adapter.run = run  # type: ignore[method-assign]
    serve(adapter)


def _force_network(run_id: str) -> None:
    try:
        socket.create_connection(("8.8.8.8", 53), timeout=3)
    except NetworkAttempt as exc:
        raise AdapterError("network_attempt", str(exc), retryable=False, run_id=run_id) from exc
    except OSError as exc:
        raise AdapterError("internal", str(exc)[:500], retryable=False, run_id=run_id) from exc
    raise AdapterError(
        "internal",
        "A connection was opened.",
        retryable=False,
        run_id=run_id,
    )


if __name__ == "__main__":
    main()
