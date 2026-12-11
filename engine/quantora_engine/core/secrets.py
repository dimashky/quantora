"""Provider credentials, held in memory only (never on disk, in env vars, argv or logs)."""

import json
import re
import threading

SECRET_NAMES = frozenset(
    {
        "alpaca.key_id",
        "alpaca.secret_key",
        "alpaca.key_type",
        "openai.api_key",
        "mcp.tokens",
        "chatgpt.access_token",
        "chatgpt.refresh_token",
        "chatgpt.account_id",
        "chatgpt.expires_at",
        "chatgpt.email",
        "chatgpt.plan",
    }
)
_MCP_TOKENS = re.compile(r"[A-Za-z0-9._~+/=-]{1,4096}\Z")


def mcp_tokens(value: str) -> dict[str, dict[str, str]]:
    try:
        records = json.loads(value)
    except (ValueError, RecursionError):
        raise ValueError("Invalid MCP credential storage.") from None
    if not isinstance(records, dict) or len(records) > 10 or len(value) > 65_536:
        raise ValueError("Invalid MCP credential storage.")
    out: dict[str, dict[str, str]] = {}
    for key, record in records.items():
        if (
            not isinstance(record, dict)
            or not isinstance(url := record.get("url"), str)
            or not isinstance(token := record.get("token"), str)
            or not _MCP_TOKENS.fullmatch(token)
        ):
            raise ValueError("Invalid MCP credential storage.")
        out[key] = {"url": url, "token": token}
    return out


_KEY_TYPES = frozenset({"paper", "live"})


class SecretStore:
    """Thread-safe: the control thread writes while request handlers and logging read."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: dict[str, str] = {}

    def set(self, name: str, value: str) -> None:
        # Error messages name the secret, never its value.
        if name not in SECRET_NAMES:
            raise ValueError(f"Unknown secret name: {name}")
        if name == "alpaca.key_type" and value not in _KEY_TYPES:
            raise ValueError("alpaca.key_type must be 'paper' or 'live'")
        if name == "openai.api_key" and (not value or any(c.isspace() for c in value)):
            raise ValueError("openai.api_key must be non-empty and contain no whitespace")
        if name == "mcp.tokens":
            mcp_tokens(value)
        with self._lock:
            self._values[name] = value

    def get(self, name: str) -> str | None:
        with self._lock:
            return self._values.get(name)

    def remove(self, name: str) -> None:
        with self._lock:
            self._values.pop(name, None)

    def values(self) -> list[str]:
        with self._lock:
            values = list(self._values.values())
            mcp = self._values.get("mcp.tokens")
            if mcp is not None:
                values.extend(record["token"] for record in mcp_tokens(mcp).values())
            return values
