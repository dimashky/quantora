"""Spike 1b/1c: install official Kronos in a throwaway venv and run a CPU reference.

Not executed by the default test suite. `main` refuses the real data folder and
exits 2 until an operator passes `--run` in their own terminal.
"""

from __future__ import annotations

import sys

from common import refuse_real_data_dir


def main() -> int:
    refuse_real_data_dir()
    if "--run" not in sys.argv:
        print("spike 1 cpu: not run (pass --run to install in a throwaway venv)")
        return 2
    print("spike 1 cpu: install path is not implemented in 3A's default suite")
    return 2


if __name__ == "__main__":
    sys.exit(main())
