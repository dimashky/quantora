"""Spike 3: Kronos input-contract checks at the pinned commit."""

from __future__ import annotations

import sys

from common import refuse_real_data_dir


def main() -> int:
    refuse_real_data_dir()
    print("spike 3: not run, blocks T6 input notes; the platform rules stay as designed")
    return 2


if __name__ == "__main__":
    sys.exit(main())
