"""Spike 5: Chronos-Bolt small versus TimesFM. Measurement only; 3A does not ship either."""

from __future__ import annotations

import sys

from common import refuse_real_data_dir


def main() -> int:
    refuse_real_data_dir()
    print("spike 5: not run, does not block 3A")
    return 2


if __name__ == "__main__":
    sys.exit(main())
