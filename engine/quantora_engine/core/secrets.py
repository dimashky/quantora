"""Provider credentials, held in memory only (never on disk, in env vars, argv or logs)."""

import threading

SECRET_NAMES = frozenset({"alpaca.key_id", "alpaca.secret_key", "alpaca.key_type"})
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
