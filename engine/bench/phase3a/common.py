"""Shared guards for Phase 3A spikes. Never touches the user's Quantora folder."""

from __future__ import annotations

import os
import platform
import tempfile
from pathlib import Path

_REAL = Path.home() / "Library" / "Application Support" / "Quantora"


def refuse_real_data_dir() -> Path:
    """Return the temporary data dir, or raise if it is missing or is the real one."""
    raw = os.environ.get("QUANTORA_DATA_DIR")
    if not raw:
        raise RuntimeError("QUANTORA_DATA_DIR must be set to a temporary directory.")
    path = Path(raw).expanduser().resolve()
    real = _REAL.resolve()
    if path == real or real in path.parents:
        raise RuntimeError(f"Refusing to use the real data folder: {path}")
    return path


def throwaway_root() -> Path:
    """A directory outside the repo and outside the user's data folder.

    Points HF_HOME at it so a spike cannot fill the default Hugging Face cache.
    """
    refuse_real_data_dir()
    root = Path(tempfile.mkdtemp(prefix="quantora-phase3a-"))
    hf = root / "hf"
    hf.mkdir()
    os.environ["HF_HOME"] = str(hf)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(hf / "hub")
    return root


def machine_info() -> dict[str, str]:
    return {
        "system": platform.system(),
        "machine": platform.machine(),
        "release": platform.release(),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
