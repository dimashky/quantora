"""Spike 4: protocol overhead. Transport is locked to Arrow IPC (ruling R1)."""

from __future__ import annotations

import sys

from common import refuse_real_data_dir


def main() -> int:
    refuse_real_data_dir()
    print("spike 4: not run, does not block T1 (transport locked by R1)")
    return 2


if __name__ == "__main__":
    sys.exit(main())
