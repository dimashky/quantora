"""JSON-lines file logging with secret redaction. Never writes to stdout."""

import json
import logging
import logging.handlers
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from quantora_engine.core.paths import DataPaths

MIN_SECRET_LEN = 8
ENGINE_LOG_NAME = "engine.log"
ENGINE_LOG_BACKUPS = 9
_HANDLER_NAME = "quantora-file"
# Their INFO lines carry every request's full URL, query string included.
_QUIET_LOGGERS = ("httpx", "httpcore")


class RedactingFilter(logging.Filter):
    def __init__(self, secrets: Callable[[], Iterable[str]]) -> None:
        super().__init__()
        self._secrets = secrets

    def _redact(self, text: str) -> str:
        # Longest first, so a secret that contains another is never left half-redacted.
        for s in sorted(self._secrets(), key=len, reverse=True):
            if len(s) >= MIN_SECRET_LEN:
                text = text.replace(s, "***")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._redact(record.getMessage())
        record.args = None
        if record.exc_info:
            record.exc_text = self._redact(logging.Formatter().formatException(record.exc_info))
            record.exc_info = None
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, str] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_text:
            data["exc"] = record.exc_text
        return json.dumps(data)


def configure_logging(
    paths: DataPaths,
    level: str = "INFO",
    secrets: Callable[[], Iterable[str]] = lambda: (),
) -> None:
    """Idempotent: replaces any handler this function installed earlier."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if h.get_name() == _HANDLER_NAME:
            root.removeHandler(h)
            h.close()
    paths.logs.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        paths.logs / ENGINE_LOG_NAME,
        maxBytes=10 * 1024 * 1024,
        backupCount=ENGINE_LOG_BACKUPS,
        encoding="utf-8",
    )
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter(secrets))
    root.setLevel(level.upper())
    root.addHandler(handler)
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
