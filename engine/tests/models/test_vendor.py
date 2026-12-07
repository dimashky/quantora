"""The vendored Kronos tree is the pinned upstream tree and nothing else."""

import hashlib
from pathlib import Path

from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.vendor import vendor_tree_sha256

VENDOR = Path(__file__).resolve().parents[2] / "workers" / "kronos" / "vendor"


def test_vendored_tree_matches_the_pin() -> None:
    spec = CATALOG["kronos-base"]
    assert spec.vendor_tree_sha256 is not None
    assert vendor_tree_sha256(VENDOR) == spec.vendor_tree_sha256


def test_vendored_tree_holds_only_model_and_licence() -> None:
    files = sorted(p.relative_to(VENDOR).as_posix() for p in VENDOR.rglob("*") if p.is_file())
    assert files == ["LICENSE", "model/__init__.py", "model/kronos.py", "model/module.py"]


def test_licence_is_mit() -> None:
    assert (VENDOR / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


def test_hash_changes_when_a_vendored_byte_changes(tmp_path: Path) -> None:
    copy = tmp_path / "vendor"
    for path in VENDOR.rglob("*"):
        if path.is_file():
            target = copy / path.relative_to(VENDOR)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    before = vendor_tree_sha256(copy)
    assert before == vendor_tree_sha256(VENDOR)
    (copy / "model" / "kronos.py").write_bytes((copy / "model" / "kronos.py").read_bytes() + b"\n#")
    assert vendor_tree_sha256(copy) != before


def test_kronos_catalog_code_pin() -> None:
    spec = CATALOG["kronos-base"]
    assert spec.code_repo == "shiyu-coder/Kronos"
    assert spec.code_commit == "67b630e67f6a18c9e9be918d9b4337c960db1e9a"
    assert hashlib.sha256(b"").hexdigest()  # sanity: hashlib available
