"""Only quantora_engine/net/ may open network connections."""

import ast
from pathlib import Path

import quantora_engine

ROOT = Path(quantora_engine.__file__).parent
BANNED_MODULES = {"httpx", "httpx2", "httpcore2", "requests", "aiohttp", "urllib.request"}


def _violations(path: Path) -> list[str]:
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
        for name in names:
            if any(name == m or name.startswith(m + ".") for m in BANNED_MODULES):
                found.append(f"{path.name}:{node.lineno} imports {name}")
        if isinstance(node, ast.Call):
            func = ast.unparse(node.func)
            if func.endswith("create_connection"):
                found.append(f"{path.name}:{node.lineno} calls {func}")
        if isinstance(node, ast.ImportFrom) and node.module == "socket":
            if any(a.name == "create_connection" for a in node.names):
                found.append(f"{path.name}:{node.lineno} imports socket.create_connection")
    return found


def test_only_net_package_touches_the_network() -> None:
    files = [p for p in ROOT.rglob("*.py") if "net" not in p.relative_to(ROOT).parts[:1]]
    assert files, "found no engine files to check"
    problems = [v for p in files for v in _violations(p)]
    assert problems == []


def test_the_check_catches_violations(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(
        "import httpx\nfrom urllib import request\nimport socket\nsocket.create_connection(1)\n"
    )
    assert len(_violations(bad)) == 3  # httpx, urllib.request and the call
    worse = tmp_path / "worse.py"
    worse.write_text("from urllib.request import urlopen\n")
    assert _violations(worse)
