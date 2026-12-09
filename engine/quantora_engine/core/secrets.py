"""Provider credentials, held in memory only (never on disk, in env vars, argv or logs)."""

import threading

SECRET_NAMES = frozenset(
    {
        "alpaca.key_id",
        "alpaca.secret_key",
        "alpaca.key_type",
        "openai.api_key",
        "chatgpt.access_token",
        "chatgpt.refresh_token",
        "chatgpt.account_id",
        "chatgpt.expires_at",
        "chatgpt.email",
        "chatgpt.plan",
    }
)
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
            return list(self._values.values())
