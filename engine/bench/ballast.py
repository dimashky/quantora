"""Memory ballast for the M7 pressure checks: hold N GB that macOS can't squeeze.

    cd engine && uv run python bench/ballast.py --gb 2 [--seconds N]

Fills N GB with random bytes (so the compressor gains nothing), then writes one byte in
every 16 KB page once a second, so the pages stay resident and dirty rather than being
compressed or quietly swapped out. Prints `HOLDING <gb> GB` once it holds the memory, then
runs until --seconds pass, or SIGINT or SIGTERM, and exits 0.
"""

import argparse
import os
import signal
import sys
import threading
import time
from collections.abc import Callable

PAGE_BYTES = 16 * 1024  # an Apple Silicon page
_FILL_CHUNK = 64 * 1024 * 1024


def run(
    gb: float,
    seconds: float | None = None,
    *,
    on_touch: Callable[[int, bytearray], None] | None = None,
    stop: threading.Event | None = None,
    on_hold: Callable[[], None] | None = None,
) -> int:
    """Hold `gb` GB until `seconds` pass or `stop` is set, writing every page each second.
    Returns the bytes held. `on_touch(pass, buffer)` runs after each pass."""
    size = int(gb * 1024**3)
    buf = bytearray(size)
    for at in range(0, size, _FILL_CHUNK):  # random bytes, a chunk at a time
        n = min(_FILL_CHUNK, size - at)
        buf[at : at + n] = os.urandom(n)
    pages = -(-size // PAGE_BYTES)
    if on_hold is not None:
        on_hold()
    stop = stop or threading.Event()
    deadline = None if seconds is None else time.monotonic() + seconds
    n = 0
    while True:
        buf[0::PAGE_BYTES] = bytes([n % 2 + 1]) * pages  # every page, unlike the last pass
        n += 1
        if on_touch is not None:
            on_touch(n, buf)
        wait = 1.0 if deadline is None else min(1.0, deadline - time.monotonic())
        if wait <= 0 or stop.wait(wait) or (deadline is not None and time.monotonic() >= deadline):
            return size


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--gb", type=float, required=True, help="gigabytes to hold")
    parser.add_argument("--seconds", type=float, default=None, help="stop after this long")
    args = parser.parse_args(argv)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    run(
        args.gb,
        args.seconds,
        stop=stop,
        on_hold=lambda: print(f"HOLDING {args.gb:g} GB", flush=True),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
