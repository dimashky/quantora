"""Where a finished forecast goes. The engine stores it; tests can pass a memory sink."""

from __future__ import annotations

import asyncio
from typing import Protocol

from quantora_engine.store.forecasts import ForecastStore


class ForecastSink(Protocol):
    async def save(self, result: object) -> str: ...


class MemorySink:
    """Test sink. It keeps every result this process produced."""

    def __init__(self) -> None:
        self.saved: list[object] = []

    async def save(self, result: object) -> str:
        self.saved.append(result)
        run_id = getattr(result, "run_id", "")
        return str(run_id)


class SqliteForecastSink:
    """The process-wide sink. Interactive rows are capped; evaluation rows are not trimmed."""

    def __init__(self, store: ForecastStore) -> None:
        self._store = store

    async def save(self, result: object) -> str:
        if not hasattr(result, "values") or not hasattr(result, "run_id"):
            raise TypeError("A forecast sink stores a forecast result.")
        return await asyncio.to_thread(self._store.save, result)
