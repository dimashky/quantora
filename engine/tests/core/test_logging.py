import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from quantora_engine.core.logging import _HANDLER_NAME, RedactingFilter, configure_logging
from quantora_engine.core.paths import DataPaths


@pytest.fixture
def paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[DataPaths]:
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(tmp_path))
    p = DataPaths.from_env()
    p.ensure()
    yield p
    root = logging.getLogger()
    for h in list(root.handlers):
        if h.get_name() == _HANDLER_NAME:
            root.removeHandler(h)
            h.close()


def _lines(paths: DataPaths) -> list[str]:
    for h in logging.getLogger().handlers:
        h.flush()
    return [ln for f in paths.logs.glob("*.log") for ln in f.read_text().splitlines()]


def test_redaction(paths: DataPaths) -> None:
    secret = "PKTEST123SECRET"
    configure_logging(paths, secrets=lambda: [secret])
    logging.getLogger("t").info(f"key={secret}")
    logging.getLogger("t").info("key=%s", secret)
    text = "\n".join(_lines(paths))
    assert "key=***" in text
    assert secret not in text


def test_longest_secret_redacted_first(paths: DataPaths) -> None:
    short, long = "ABCDEFGH", "ABCDEFGH-TAIL-9876"
    configure_logging(paths, secrets=lambda: [short, long])
    logging.getLogger("t").info(f"token={long}")
    text = "\n".join(_lines(paths))
    assert "token=***" in text
    assert "TAIL-9876" not in text


def test_exception_redacted(paths: DataPaths) -> None:
    secret = "PKTEST123SECRET"
    configure_logging(paths, secrets=lambda: [secret])
    try:
        raise RuntimeError(f"bad key {secret}")
    except RuntimeError:
        logging.getLogger("t").exception("failed with %s", secret)
    lines = _lines(paths)
    assert len(lines) == 1
    d = json.loads(lines[0])
    assert d["msg"] == "failed with ***"
    assert "RuntimeError: bad key ***" in d["exc"]
    assert secret not in lines[0]


def test_short_secrets_not_redacted() -> None:
    f = RedactingFilter(lambda: ["short"])
    rec = logging.LogRecord("n", logging.INFO, "p", 1, "a short one", None, None)
    f.filter(rec)
    assert rec.getMessage() == "a short one"


def test_json_lines_and_idempotent(paths: DataPaths) -> None:
    configure_logging(paths)
    configure_logging(paths)
    logging.getLogger("quantora.t").warning("hello")
    lines = _lines(paths)
    assert len(lines) == 1
    d = json.loads(lines[0])
    assert d["msg"] == "hello"
    assert d["level"] == "WARNING"
    assert d["logger"] == "quantora.t"
    assert "ts" in d


def test_no_stdout_logging(paths: DataPaths, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(paths)
    logging.getLogger("t").info("quiet")
    out = capsys.readouterr()
    assert out.out == ""
