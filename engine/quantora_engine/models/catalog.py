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
    code_repo: str | None = None
    code_commit: str | None = None
    vendor_tree_sha256: str | None = None
    quantile_levels: tuple[float, ...] = ()


def _kronos_base() -> ModelSpec:
    """Pins from spike 1. Peak is the ceiling MiB of mps-c512-h120-b1.

    See engine/bench/results/phase3b/spike2_memory.json (peak 2172291040 bytes).
    """
    return ModelSpec(
        id="kronos-base",
        name="Kronos base",
        family="kronos",
        variant="base",
        licence="MIT",
        outputs="sample_paths",
        channels=("open", "high", "low", "close", "volume", "amount"),
        uses_volume=True,
        max_context=512,
        min_context=1,
        max_horizon=120,
        weights=(
            WeightFile(
                "NeoQuasar/Kronos-base",
                "2b554741eca47781b64468546e77fef3e85130e6",
                "config.json",
                "77ebc3038b647709b92be002f801d72e1a385f4c8c2c5aa1cc6cf21fcfe44eb2",
                228,
            ),
            WeightFile(
                "NeoQuasar/Kronos-base",
                "2b554741eca47781b64468546e77fef3e85130e6",
                "model.safetensors",
                "abff193acab6db1a0368e9773e75799d11403b6d054ee6d5f0a11aeabc5f4b83",
                409264008,
            ),
            WeightFile(
                "NeoQuasar/Kronos-Tokenizer-base",
                "0e0117387f39004a9016484a186a908917e22426",
                "config.json",
                "2366e7ccfec76cbc19cf3c4c1b9c5d901be336ca1e83f2d2292c9bff381b77a2",
                301,
            ),
            WeightFile(
                "NeoQuasar/Kronos-Tokenizer-base",
                "0e0117387f39004a9016484a186a908917e22426",
                "model.safetensors",
                "59d85f6af76a2c3b8240ea06cb21db4213b4eeca053f246b23e29cf832fc6bee",
                15842368,
            ),
        ),
        worker="kronos",
        peak_mb=2072,
        code_repo="shiyu-coder/Kronos",
        code_commit="67b630e67f6a18c9e9be918d9b4337c960db1e9a",
        vendor_tree_sha256="5a0704cdd708803d8fc6b518f7477d5e207a0f83fc38156c4e867de6f46ea4eb",
    )


def _chronos_bolt_small() -> ModelSpec:
    """Pins from spike 5.

    `peak_mb` is the CPU footprint in MiB, times the residency factor, rounded up.
    See engine/bench/results/phase3d/spike5_alternative.json (peak 543262256 bytes).
    """
    revision = "772f3d25d38aec6d914c8949dab4462e2d46f5d8"
    return ModelSpec(
        id="chronos-bolt-small",
        name="Chronos-Bolt small",
        family="chronos",
        variant="bolt-small",
        licence="Apache-2.0",
        outputs="quantiles",
        channels=("close",),
        uses_volume=False,
        max_context=2048,
        min_context=1,
        max_horizon=64,
        weights=(
            WeightFile(
                "amazon/chronos-bolt-small",
                revision,
                "config.json",
                "9ca0ebbe049ccebacb0546361e8aa728f0cf104cd18d1838d78d296aa317bd21",
                1121,
            ),
            WeightFile(
                "amazon/chronos-bolt-small",
                revision,
                "model.safetensors",
                "06a6a19bbe74bc10a9cd193bd4bf2bf638ae07f7e0d51653ae7ab8ea968a21dd",
                190888824,
            ),
        ),
        worker="chronos",
        peak_mb=648,
        quantile_levels=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9),
    )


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


def build_catalog(specs: dict[str, ModelSpec]) -> dict[str, ModelSpec]:
    """Validate every pin. Import fails when a catalog entry is not safe to load."""
    for spec in specs.values():
        validate_spec(spec)
    return dict(specs)


CATALOG: dict[str, ModelSpec] = build_catalog(
    {"kronos-base": _kronos_base(), "chronos-bolt-small": _chronos_bolt_small()}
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
