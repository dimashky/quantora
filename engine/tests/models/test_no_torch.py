"""The engine package does not import a model stack."""

import ast
import subprocess
import sys
from pathlib import Path

import quantora_engine

BANNED = ("torch", "transformers", "huggingface_hub", "safetensors")


def _violations(path: Path) -> list[str]:
    found: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        for name in names:
            if any(name == banned or name.startswith(banned + ".") for banned in BANNED):
                found.append(f"{path.name}:{node.lineno} imports {name}")
    return found


def test_engine_source_does_not_import_torch_or_hub() -> None:
    root = Path(quantora_engine.__file__).parent
    problems = [item for path in root.rglob("*.py") for item in _violations(path)]
    assert problems == []


def test_importing_engine_does_not_load_torch() -> None:
    code = "import quantora_engine, sys; raise SystemExit(0 if 'torch' not in sys.modules else 1)"
    proc = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
