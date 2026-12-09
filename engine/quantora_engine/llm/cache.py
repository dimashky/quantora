"""Results of earlier calls, so a repeated question costs nothing (design D5)."""

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any

from quantora_engine.store.sqlite import AppDB

TTL_S = 24 * 3600


def cache_key(backend: str, model: str, tier: str, payload: Any, schema_version: str) -> str:
    canonical = json.dumps(
        [backend, model, tier, payload, schema_version],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


class LlmCache:
    def __init__(self, db: AppDB, clock: Callable[[], float] = time.time) -> None:
        self._db = db
        self._clock = clock

    def get(
        self, key: str, still_valid: Callable[[Any], bool] | None = None
    ) -> dict[str, Any] | None:
        rows = self._db.execute(
            "SELECT expires_at, datasets_json, result_json FROM llm_cache WHERE key = ?", (key,)
        )
        if not rows:
            return None
        row = rows[0]
        if row["expires_at"] <= int(self._clock() * 1000):
            return None
        if still_valid is not None and not still_valid(json.loads(row["datasets_json"])):
            return None
        result: dict[str, Any] = json.loads(row["result_json"])
        return result

    def put(self, key: str, result: dict[str, Any], datasets: Any = None) -> None:
        now = int(self._clock() * 1000)
        with self._db.tx() as conn:
            conn.execute("DELETE FROM llm_cache WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache (key, created_at, expires_at, datasets_json, "
                "result_json) VALUES (?, ?, ?, ?, ?)",
                (key, now, now + TTL_S * 1000, json.dumps(datasets or []), json.dumps(result)),
            )

    def clear(self) -> None:
        with self._db.tx() as conn:
            conn.execute("DELETE FROM llm_cache")
