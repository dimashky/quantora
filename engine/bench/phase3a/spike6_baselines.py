"""Spike 6: numpy versus statsmodels for the baselines 3C might need. Does not change 3A."""

from __future__ import annotations

import sys

from common import refuse_real_data_dir


def main() -> int:
    refuse_real_data_dir()
    print("spike 6: not run, does not block 3A")
    return 2


if __name__ == "__main__":
    sys.exit(main())
