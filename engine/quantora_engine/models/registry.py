"""What is installed and whether the worker environment matches its lock."""

from __future__ import annotations

import hashlib
from pathlib import Path

from quantora_engine.models.catalog import ModelSpec, get_spec
from quantora_engine.models.install import matching, weight_path


def worker_root(model_id: str) -> Path:
    return Path(__file__).resolve().parents[2] / "workers" / model_id


def environment_ready(model_id: str) -> bool:
    root = worker_root(model_id)
    interpreter = root / ".venv" / "bin" / "python"
    stamp = root / ".venv" / ".quantora-lock-sha"
    lock = root / "uv.lock"
    if not interpreter.is_file() or not stamp.is_file() or not lock.is_file():
        return False
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()
    return stamp.read_text(encoding="utf-8").strip() == digest


def missing_parts(models_root: Path, spec: ModelSpec) -> list[str]:
    missing: list[str] = []
    if not environment_ready(spec.id):
        missing.append("environment")
    if any(not matching(weight_path(models_root, spec, weight), weight) for weight in spec.weights):
        missing.append("weights")
    return missing


def is_installed(app_db: object, model_id: str) -> bool:
    rows = app_db.execute(  # type: ignore[attr-defined]
        "SELECT 1 FROM model_installs WHERE model_id = ?", (model_id,)
    )
    return bool(rows)


def describe(models_root: Path, model_id: str) -> dict[str, object]:
    spec = get_spec(model_id)
    return {
        "id": spec.id,
        "name": spec.name,
        "missing": missing_parts(models_root, spec),
        "environment_ready": environment_ready(spec.id),
        "worker": spec.worker,
    }
