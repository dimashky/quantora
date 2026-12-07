"""Pinned model specs. Real Kronos values are added only from a spike ruling."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from quantora_engine.models.errors import ModelError
from quantora_engine.net.gateway import MODEL_HOSTS

_SHA = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_WEIGHT = {".safetensors", ".json"}


@dataclass(frozen=True)
class WeightFile:
    repo_id: str
    revision: str
    path: str
    sha256: str
    bytes: int


@dataclass(frozen=True)
class ModelSpec:
    id: str
    name: str
    family: str
    variant: str
    licence: str
    outputs: Literal["sample_paths", "quantiles"]
    channels: tuple[str, ...]
    uses_volume: bool
    max_context: int
    min_context: int
    max_horizon: int
    weights: tuple[WeightFile, ...]
    worker: str | None
    peak_mb: int


CATALOG: dict[str, ModelSpec] = {}


def resolve_url(weight: WeightFile) -> str:
    return f"https://huggingface.co/{weight.repo_id}/resolve/{weight.revision}/{weight.path}"


def validate_spec(spec: ModelSpec) -> None:
    if not spec.weights:
        raise ModelError(
            "models.bad_spec", f"{spec.id} has no weight files.", "Pin at least one file."
        )
    for weight in spec.weights:
        suffix = "." + weight.path.rsplit(".", 1)[-1] if "." in weight.path else ""
        if suffix not in _WEIGHT:
            raise ModelError(
                "models.bad_spec",
                f"{weight.path} is not a safetensors or JSON file.",
                "Quantora does not load pickle checkpoints.",
            )
        if not _SHA.match(weight.sha256):
            raise ModelError(
                "models.bad_spec",
                f"{weight.path} has no SHA-256 pin.",
                "Every weight file needs a 64-character hex checksum.",
            )
        if not _COMMIT.match(weight.revision):
            raise ModelError(
                "models.bad_spec",
                f"{weight.repo_id} is not pinned to a full commit.",
                "The revision has to be 40 hex characters.",
            )
        host = urlsplit(resolve_url(weight)).hostname or ""
        if host not in MODEL_HOSTS:
            raise ModelError(
                "models.bad_spec",
                f"{host} is not a model host Quantora is allowed to use.",
                "Add the host in a reviewed change, or place the file yourself.",
            )


def get_spec(model_id: str) -> ModelSpec:
    try:
        spec = CATALOG[model_id]
    except KeyError as exc:
        raise ModelError(
            "models.unknown",
            f"Quantora has no model named {model_id}.",
            "Check the model id.",
            status=404,
        ) from exc
    validate_spec(spec)
    return spec
