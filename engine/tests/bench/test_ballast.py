"""The memory ballast used for the M7 pressure checks."""

import subprocess
import sys
import time
from pathlib import Path

from bench import ballast

PAGE = ballast.PAGE_BYTES


def test_ballast_holds_and_retouches() -> None:
    passes: list[int] = []
    seen: list[bytes] = []

    def on_touch(n: int, buf: bytearray) -> None:
        passes.append(n)
        seen.append(bytes(buf[0::PAGE]))  # one byte from every page

    held = ballast.run(gb=0.01, seconds=2.5, on_touch=on_touch)
    assert held == int(0.01 * 1024**3)
    assert len(passes) >= 2
    # Each pass writes every page, with a mark that differs from the last pass.
    for a, b in zip(seen, seen[1:], strict=False):
        assert len(a) == len(b) == -(-held // PAGE)
        assert all(x != y for x, y in zip(a, b, strict=True))


def test_ballast_script_says_what_it_holds_and_stops_on_sigterm() -> None:
    script = Path(ballast.__file__)
    proc = subprocess.Popen(
        [sys.executable, str(script), "--gb", "0.01"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "HOLDING 0.01 GB"
        time.sleep(0.3)
        proc.terminate()
        assert proc.wait(timeout=5) == 0
    finally:
        proc.kill()
