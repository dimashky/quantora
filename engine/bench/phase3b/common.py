"""Shared helpers for the Phase 3B spikes. The worker can import this module.

`snapshot_dirs` is the only function that imports the engine, and it does so lazily,
so the Kronos venv can import the pure helpers.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd

_REAL = Path.home() / "Library" / "Application Support" / "Quantora"

WEIGHTS_OWNER_COMMAND = (
    "HF_HUB_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub "
    "hf download NeoQuasar/Kronos-base --revision 2b554741eca47781b64468546e77fef3e85130e6"
    " && HF_HUB_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub "
    "hf download NeoQuasar/Kronos-Tokenizer-base "
    "--revision 0e0117387f39004a9016484a186a908917e22426"
)
VENV_OWNER_COMMAND = "make setup-models"

MIB = 1024 * 1024
ECONOMY_LIMIT_MB = 3072
RESIDENCY_SAFETY = 1.25


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def worker_python() -> Path:
    return repo_root() / "engine" / "workers" / "kronos" / ".venv" / "bin" / "python"


def cell_script() -> Path:
    return Path(__file__).resolve().parent / "kronos_cell.py"


def results_dir() -> Path:
    path = repo_root() / "engine" / "bench" / "results" / "phase3b"
    path.mkdir(parents=True, exist_ok=True)
    return path


def quick() -> bool:
    return os.environ.get("QUANTORA_SPIKE_QUICK") == "1"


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


def seed_for(run_seed: int, first_sample: int) -> int:
    """31-bit mix ruled for spike 3e. Do not change the constants."""
    mixed = (int(run_seed) * 0x9E3779B1) ^ (int(first_sample) * 0x85EBCA6B)
    return mixed & 0x7FFFFFFF


def _revisions() -> tuple[str, str]:
    """Model revision, then tokenizer revision. The worker venv has no engine install."""
    try:
        from quantora_engine.models.catalog import CATALOG
    except ImportError:
        text = (repo_root() / "engine" / "quantora_engine" / "models" / "catalog.py").read_text(
            encoding="utf-8"
        )
        found = re.findall(
            r'WeightFile\(\s*"(NeoQuasar/[^"]+)",\s*"([0-9a-f]{40})"',
            text,
        )
        model = next(rev for repo, rev in found if repo == "NeoQuasar/Kronos-base")
        tokenizer = next(rev for repo, rev in found if repo == "NeoQuasar/Kronos-Tokenizer-base")
        return model, tokenizer
    weights = CATALOG["kronos-base"].weights
    model = next(
        item.revision
        for item in weights
        if item.repo_id == "NeoQuasar/Kronos-base" and item.path == "model.safetensors"
    )
    tokenizer = next(
        item.revision
        for item in weights
        if item.repo_id == "NeoQuasar/Kronos-Tokenizer-base" and item.path == "model.safetensors"
    )
    return model, tokenizer


def snapshot_dirs() -> tuple[Path, Path]:
    """Model snapshot directory, then tokenizer snapshot directory."""
    raw = os.environ.get("QUANTORA_HF_CACHE")
    if not raw:
        raise RuntimeError("QUANTORA_HF_CACHE is not set.")
    hub = Path(raw).expanduser()
    model_rev, tok_rev = _revisions()
    model = hub / "models--NeoQuasar--Kronos-base" / "snapshots" / model_rev
    tokenizer = hub / "models--NeoQuasar--Kronos-Tokenizer-base" / "snapshots" / tok_rev
    return model, tokenizer


def missing_reason() -> str | None:
    """Owner command when weights or the worker venv are missing, else None."""
    blocked = blocked_reason()
    if blocked is None:
        return None
    return f"{blocked['owner_command']} ({blocked['reason']})"


def blocked_reason() -> dict[str, str] | None:
    """Why a spike cannot run, with the owner command, or None when it can."""
    reasons: list[str] = []
    commands: list[str] = []
    if not worker_python().is_file():
        reasons.append("worker venv is missing")
        commands.append(VENV_OWNER_COMMAND)
    try:
        model_dir, tokenizer_dir = snapshot_dirs()
    except RuntimeError as exc:
        reasons.append(str(exc))
        commands.append(WEIGHTS_OWNER_COMMAND)
    else:
        missing = [
            str(path)
            for path in (
                model_dir / "model.safetensors",
                tokenizer_dir / "model.safetensors",
            )
            if not path.is_file()
        ]
        if missing:
            reasons.append("weight snapshot is missing: " + ", ".join(missing))
            commands.append(WEIGHTS_OWNER_COMMAND)
    if not reasons:
        return None
    unique = list(dict.fromkeys(commands))
    return {"reason": "; ".join(reasons), "owner_command": " && ".join(unique)}


def machine() -> dict[str, object]:
    chip = _cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
    memory = int(_cmd(["sysctl", "-n", "hw.memsize"]))
    macos = _cmd(["sw_vers", "-productVersion"])
    torch_version: str | None
    try:
        import torch

        torch_version = str(torch.__version__)
    except ImportError:
        torch_version = None
    root = repo_root()
    commit = _cmd(["git", "rev-parse", "HEAD"], cwd=root)
    dirty = _cmd(["git", "status", "--porcelain"], cwd=root) != ""
    return {
        "chip": chip,
        "memory_bytes": memory,
        "macos": macos,
        "python": platform.python_version(),
        "torch": torch_version,
        "git_commit": commit,
        "git_dirty": dirty,
    }


def _cmd(argv: list[str], cwd: Path | None = None) -> str:
    return subprocess.check_output(argv, cwd=cwd, text=True).strip()


def synthetic_ohlcv(n: int, seed: int, *, flat: bool = False) -> pd.DataFrame:
    """Seeded OHLCV. `flat=True` makes open, high, low and close one constant price."""
    if n < 1:
        raise ValueError("n must be at least 1")
    rng = np.random.default_rng(int(seed))
    if flat:
        price = np.full(n, 100.0, dtype=np.float64)
        open_ = high = low = close = price
        volume = rng.uniform(100.0, 1000.0, size=n)
    else:
        steps = rng.normal(0.0, 0.01, size=n)
        close = 100.0 * np.exp(np.cumsum(steps))
        open_ = np.empty(n, dtype=np.float64)
        open_[0] = 100.0
        if n > 1:
            open_[1:] = close[:-1]
        wick = np.abs(rng.normal(0.0, 0.002, size=n))
        high = np.maximum(open_, close) * (1.0 + wick)
        low = np.minimum(open_, close) * (1.0 - wick)
        volume = rng.uniform(100.0, 1000.0, size=n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": volume})


def jsonable(value: object) -> object:
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return jsonable(value.tolist())
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if np.isfinite(number) else None
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Cannot write {type(value).__name__} to JSON")


def write_json(name: str, payload: dict[str, object]) -> Path:
    path = results_dir() / f"{name}.json"
    path.write_text(json.dumps(jsonable(payload), indent=2) + "\n", encoding="utf-8")
    return path


def clean_env(data_dir: Path | None = None) -> dict[str, str]:
    """Environment for a worker-venv child. No parent secrets are copied."""
    if data_dir is not None:
        os.environ["QUANTORA_DATA_DIR"] = str(data_dir)
    return _child_env()


def child_env() -> dict[str, str]:
    return clean_env()


def _child_env() -> dict[str, str]:
    data = refuse_real_data_dir()
    home = data / "spike-home"
    tmp = data / "tmp"
    cache = data / "xdg-cache"
    for path in (home, tmp, cache):
        path.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "C.UTF-8",
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "XDG_CACHE_HOME": str(cache),
        "QUANTORA_DATA_DIR": str(data),
        "HF_HUB_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "HF_HUB_DISABLE_PROGRESS_BARS": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "PYTORCH_ENABLE_MPS_FALLBACK": "0",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    hf = os.environ.get("QUANTORA_HF_CACHE")
    if hf:
        env["QUANTORA_HF_CACHE"] = hf
        env["HUGGINGFACE_HUB_CACHE"] = hf
    if quick():
        env["QUANTORA_SPIKE_QUICK"] = "1"
    return env
