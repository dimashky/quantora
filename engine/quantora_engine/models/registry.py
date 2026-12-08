"""What is installed and whether the worker environment matches its lock."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from quantora_engine.models.catalog import ModelSpec, get_spec
from quantora_engine.models.errors import ModelError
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


def worker_command(spec: ModelSpec) -> tuple[Path, list[str]]:
    if spec.worker == "fake":
        return Path(sys.executable), ["-m", "quantora_protocol.fake"]
    if spec.worker == "kronos":
        python = worker_root("kronos") / ".venv" / "bin" / "python"
        return python, ["-m", "quantora_kronos"]
    if spec.worker == "chronos":
        python = worker_root("chronos") / ".venv" / "bin" / "python"
        return python, ["-m", "quantora_chronos"]
    raise ModelError(
        "models.no_worker",
        f"{spec.name} has no runner yet.",
        "The weights can be installed. Running this model comes in a later version.",
        status=409,
    )


def require_environment(spec: ModelSpec) -> None:
    if spec.worker in {None, "fake"}:
        return
    if not environment_ready(spec.worker):
        message = (
            "The Kronos environment is not set up."
            if spec.worker == "kronos"
            else f"The {spec.name} environment is not set up."
        )
        raise ModelError(
            "models.env_missing",
            message,
            "Run `make setup-models` in a terminal, then load again.",
            status=409,
        )


def missing_parts(models_root: Path, spec: ModelSpec) -> list[str]:
    missing: list[str] = []
    env_id = spec.worker if spec.worker not in {None, "fake"} else spec.id
    if not environment_ready(env_id):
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
    missing = missing_parts(models_root, spec)
    return {
        "id": spec.id,
        "name": spec.name,
        "missing": missing,
        "environment_ready": "environment" not in missing,
        "worker": spec.worker,
    }
