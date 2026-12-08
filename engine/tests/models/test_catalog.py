"""Catalog pins refuse anything that is not a hashed safetensors or JSON file."""

import ast
import json
from pathlib import Path

import pytest

import quantora_engine
from quantora_engine.models.catalog import CATALOG, ModelSpec, WeightFile, validate_spec
from quantora_engine.models.errors import ModelError


def _weight(**overrides: object) -> WeightFile:
    data: dict[str, object] = {
        "repo_id": "NeoQuasar/Kronos-base",
        "revision": "a" * 40,
        "path": "model.safetensors",
        "sha256": "ab" * 32,
        "bytes": 12,
    }
    data.update(overrides)
    return WeightFile(**data)  # type: ignore[arg-type]


def _spec(weight: WeightFile) -> ModelSpec:
    return ModelSpec(
        id="fake-model",
        name="Fake",
        family="fake",
        variant="base",
        licence="test",
        outputs="sample_paths",
        channels=("close",),
        uses_volume=False,
        max_context=512,
        min_context=8,
        max_horizon=48,
        weights=(weight,),
        worker=None,
        peak_mb=64,
    )


def test_validator_refuses_pickle_extension_bad_hash_and_short_revision() -> None:
    with pytest.raises(ModelError, match="pickle|safetensors"):
        validate_spec(_spec(_weight(path="model.bin")))
    with pytest.raises(ModelError, match="SHA-256"):
        validate_spec(_spec(_weight(sha256="abc")))
    with pytest.raises(ModelError, match="commit"):
        validate_spec(_spec(_weight(revision="abc")))


def test_kronos_base_pin_matches_spike_json() -> None:
    measured = json.loads(
        (Path(__file__).parents[2] / "bench/results/phase3a/spike1_metadata.json").read_text()
    )
    spec = CATALOG["kronos-base"]
    assert spec.worker == "kronos"
    assert spec.code_commit == measured["code"]["commit"]
    assert spec.peak_mb == 2072
    pinned = {
        (weight.repo_id, weight.path): (weight.sha256, weight.bytes) for weight in spec.weights
    }
    for repo in measured["weights"]:
        for item in repo["files"]:
            assert pinned[(repo["repo_id"], item["path"])] == (item["sha256"], item["bytes"])


def test_bad_pin_fails_when_the_catalog_is_built() -> None:
    from quantora_engine.models.catalog import build_catalog

    with pytest.raises(ModelError, match="safetensors|pickle"):
        build_catalog({"bad": _spec(_weight(path="model.bin"))})


def test_catalog_ids_do_not_include_kronos_mlx() -> None:
    assert "kronos-mlx" not in CATALOG
    assert set(CATALOG) == {"kronos-base", "chronos-bolt-small"}


def test_only_install_route_submits_model_install() -> None:
    root = Path(quantora_engine.__file__).parent
    callers: list[str] = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name == "submit_model_install":
                callers.append(str(path.relative_to(root)))
    assert "context.py" not in callers
    assert "__main__.py" not in callers
    assert all(item == "api/routes/models.py" or item == "models/install.py" for item in callers)
