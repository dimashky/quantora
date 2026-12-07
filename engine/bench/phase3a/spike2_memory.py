"""Spike 2: Kronos memory and time grid. Measures a child process from outside."""

from __future__ import annotations

import sys

from common import refuse_real_data_dir


def main() -> int:
    refuse_real_data_dir()
    print("spike 2: not run, blocks T6 until spike 1 cpu has a working venv")
    return 2


if __name__ == "__main__":
    sys.exit(main())
