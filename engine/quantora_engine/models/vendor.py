"""Hash of a vendored source tree, so a byte change fails the default suite."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path


def _included(path: Path, root: Path) -> bool:
    if not path.is_file():
        return False
    relative = path.relative_to(root)
    if "__pycache__" in relative.parts:
        return False
    return path.suffix != ".pyc"


def vendor_tree_sha256(root: Path) -> str:
    """SHA-256 over sorted lines of relative path, a NUL, and the file's SHA-256."""
    files = sorted(
        (path for path in root.rglob("*") if _included(path, root)),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(root).as_posix()
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        digest.update(f"{relative}\0{file_hash}\n".encode())
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        raise SystemExit("usage: python -m quantora_engine.models.vendor <dir>")
    print(vendor_tree_sha256(Path(args[0])))


if __name__ == "__main__":
    main()
